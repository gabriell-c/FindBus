"""IDENTITY MANAGER — gera "pessoas" sintéticas com fingerprint coerente.

Uma identidade é um seed determinístico que produz um bundle completo e
*reaisitico*: UA + browser + plataforma + viewport + Accept-Language +
timezone + WebGL vendor/renderer que combinam entre si (ex.: Chrome 131 no
Windows nunca reporta renderer de M1).

Regra do sistema: cada identidade fica pareada com UMA saída de IP
(um proxy específico ou o IP direto). Se a saída muda, a identidade muda —
o padrão "mesmo cookie/face em IP novo" é exatamente o que denuncia VPN.
"""
from __future__ import annotations

import json
import random
import time
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import List, Optional

from src.config import settings, BASE_DIR

# Combinações realistas (browser, plataforma, UA, WebGL vendor/renderer, sec-ch-ua).
# Pesos: Windows+Chrome domina, macOS/Edge/Firefox em frequência plausível.
# `sec_ch_ua` DEVE casar com a versão do UA — site anti-bot cruza os dois e
# divergência é sinal forte de spoof.
_BROWSE_PROFILES: List[dict] = [
    {
        "weight": 4, "browser": "chrome", "platform": "windows",
        "ua": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
        "sec_ch_ua": '"Google Chrome";v="131", "Chromium";v="131", "Not_A Brand";v="24"',
        "sec_ch_ua_platform": '"Windows"',
        "webgl": ("Google Inc. (Intel)", "ANGLE (Intel, Intel(R) UHD Graphics 630 Direct3D11 vs_5_0 ps_5_0)"),
    },
    {
        "weight": 2, "browser": "chrome", "platform": "windows",
        "ua": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/133.0.0.0 Safari/537.36",
        "sec_ch_ua": '"Google Chrome";v="133", "Chromium";v="133", "Not_A Brand";v="24"',
        "sec_ch_ua_platform": '"Windows"',
        "webgl": ("Google Inc. (NVIDIA)", "ANGLE (NVIDIA, NVIDIA GeForce GTX 1650 Direct3D11 vs_5_0 ps_5_0)"),
    },
    {
        "weight": 2, "browser": "edge", "platform": "windows",
        "ua": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36 Edg/131.0.0.0",
        "sec_ch_ua": '"Microsoft Edge";v="131", "Chromium";v="131", "Not_A Brand";v="24"',
        "sec_ch_ua_platform": '"Windows"',
        "webgl": ("Google Inc. (Intel)", "ANGLE (Intel, Intel(R) Iris(R) Xe Graphics Direct3D11 vs_5_0 ps_5_0)"),
    },
    {
        "weight": 2, "browser": "firefox", "platform": "windows",
        "ua": "Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:133.0) Gecko/20100101 Firefox/133.0",
        "sec_ch_ua": None,  # Firefox não envia sec-ch-ua
        "sec_ch_ua_platform": None,
        "webgl": ("Mozilla", "Intel(R) Iris(R) Xe Graphics"),
    },
    {
        "weight": 2, "browser": "chrome", "platform": "macos",
        "ua": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/133.0.0.0 Safari/537.36",
        "sec_ch_ua": '"Google Chrome";v="133", "Chromium";v="133", "Not_A Brand";v="24"',
        "sec_ch_ua_platform": '"macOS"',
        "webgl": ("Google Inc. (Apple)", "ANGLE (Apple, Apple M2)"),
    },
    {
        "weight": 1, "browser": "firefox", "platform": "macos",
        "ua": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10.15; rv:133.0) Gecko/20100101 Firefox/133.0",
        "sec_ch_ua": None,
        "sec_ch_ua_platform": None,
        "webgl": ("Mozilla", "ANGLE (Apple, Apple M2, OpenGL 4.1)"),
    },
]

_VIEWPORTS = [(1920, 1080), (1536, 864), (1366, 768), (1440, 900)]
# pt-BR em primeiro lugar, inglês de fallback — padrão de usuário brasileiro.
_LANGUAGES = ["pt-BR", "pt", "en-US", "en"]


@dataclass
class IdentityBundle:
    seed: int
    user_agent: str
    browser: str
    platform: str
    viewport_width: int
    viewport_height: int
    locale: str
    languages: List[str]
    timezone: str
    webgl_vendor: str
    webgl_renderer: str
    sec_ch_ua: Optional[str] = None          # None = Firefox (não envia o header)
    sec_ch_ua_platform: Optional[str] = None
    device_memory: int = 8
    hardware_concurrency: int = 8
    created_at: float = 0.0

    def context_kwargs(self) -> dict:
        """Kwargs do launch_persistent_context (patchright/playwright)."""
        headers = {"Accept-Language": ", ".join(self.languages)}
        if self.sec_ch_ua:
            # Alinhamento total: sec-ch-ua bate com a versão do UA.
            headers["sec-ch-ua"] = self.sec_ch_ua
            headers["sec-ch-ua-mobile"] = "?0"
            if self.sec_ch_ua_platform:
                headers["sec-ch-ua-platform"] = self.sec_ch_ua_platform
        return {
            "user_agent": self.user_agent,
            "viewport": {"width": self.viewport_width, "height": self.viewport_height},
            "screen": {"width": self.viewport_width, "height": self.viewport_height},
            "locale": self.locale,
            "timezone_id": self.timezone,
            "extra_http_headers": headers,
        }

    def to_json(self) -> str:
        return json.dumps(asdict(self), ensure_ascii=False)

    @classmethod
    def from_json(cls, raw: str) -> "IdentityBundle":
        return cls(**json.loads(raw))


class IdentityManager:
    """Gerencia a criação e persistência das identidades sintéticas."""

    def __init__(self, root: Optional[Path] = None) -> None:
        self.root = Path(root) if root else BASE_DIR / "data" / "stealth_state" / "identities"
        self.root.mkdir(parents=True, exist_ok=True)

    def generate(self, seed: int) -> IdentityBundle:
        """Seed -> bundle determinístico (mesmo seed, mesmo bundle sempre)."""
        rng = random.Random(seed)
        profile = rng.choices(_BROWSE_PROFILES, weights=[p["weight"] for p in _BROWSE_PROFILES])[0]
        vw, vh = rng.choice(_VIEWPORTS)
        vendor, renderer = profile["webgl"]
        return IdentityBundle(
            seed=seed,
            user_agent=profile["ua"],
            browser=profile["browser"],
            platform=profile["platform"],
            viewport_width=vw,
            viewport_height=vh,
            locale="pt-BR",
            languages=list(_LANGUAGES),
            timezone="America/Sao_Paulo",
            webgl_vendor=vendor,
            webgl_renderer=renderer,
            sec_ch_ua=profile.get("sec_ch_ua"),
            sec_ch_ua_platform=profile.get("sec_ch_ua_platform"),
            device_memory=rng.choice([4, 8, 8, 16]),
            hardware_concurrency=rng.choice([4, 8, 8, 16]),
            created_at=time.time(),
        )

    def save(self, bundle: IdentityBundle) -> None:
        (self.root / f"id-{bundle.seed}.json").write_text(bundle.to_json(), encoding="utf-8")

    def load(self, seed: int) -> IdentityBundle:
        """Carrega identidade persistida; gera e persiste se não existir."""
        path = self.root / f"id-{seed}.json"
        if path.exists():
            return IdentityBundle.from_json(path.read_text(encoding="utf-8"))
        bundle = self.generate(seed)
        self.save(bundle)
        return bundle

    def new_seed(self, taken: set) -> int:
        """Seed novo, fora dos já usados (32 bits, colisão praticamente impossível)."""
        while True:
            seed = random.SystemRandom().randint(1, 2**31 - 1)
            if seed not in taken:
                return seed

    def profile_dir(self, seed: int) -> Path:
        """Perfil Chromium persistente por identidade (cookies/fingerprint duram entre buscas)."""
        d = Path(settings.scraping.browser_profile_dir) / f"id-{seed}"
        d.mkdir(parents=True, exist_ok=True)
        return d

    def forget(self, seed: int) -> None:
        """Retira uma identidade queimada: apaga o bundle e o perfil Chromium.

        Uma identidade que acumulou challenge em vários IPs é a 'pessoa' que
        ficou marcada; reaproveitá-la só repõe a suspeita. Joga tudo fora e
        força um novo seed no próximo par.
        """
        import shutil
        import logging

        log = logging.getLogger(__name__)
        ident_file = self.root / f"id-{seed}.json"
        if ident_file.exists():
            ident_file.unlink()
        prof = Path(settings.scraping.browser_profile_dir) / f"id-{seed}"
        if prof.exists():
            shutil.rmtree(prof, ignore_errors=True)
        log.info(f"IdentityManager: identidade {seed} retirada (bundle + perfil apagados)")


def stealth_init_script(bundle: IdentityBundle) -> str:
    """Init-script que aplica o spoof de WebGL + device ao contexto.

    Faz o browser reportar o vendor/renderer, deviceMemory e
    hardwareConcurrency da identidade (coerentes entre si).
    """
    return f"""
(() => {{
  const vendor = {json.dumps(bundle.webgl_vendor)};
  const renderer = {json.dumps(bundle.webgl_renderer)};
  const deviceMemory = {bundle.device_memory};
  const hw = {bundle.hardware_concurrency};
  const patchWebGL = (proto) => {{
    if (!proto) return;
    const orig = proto.getParameter;
    proto.getParameter = function (p) {{
      if (p === 37445) return vendor;   // UNDEFINED WebGL. UNDEFINED
      if (p === 37446) return renderer; // UNDEFINED WebGL. UNDEFINED
      return orig.call(this, p);
    }};
  }};
  if (window.WebGLRenderingContext) patchWebGL(window.WebGLRenderingContext.prototype);
  if (window.WebGL2RenderingContext) patchWebGL(window.WebGL2RenderingContext.prototype);
  const def = (obj, k, v) => {{
    try {{ Object.defineProperty(obj, k, {{ get: () => v, configurable: true }}); }} catch (e) {{}}
  }};
  def(navigator, 'deviceMemory', deviceMemory);
  def(navigator, 'hardwareConcurrency', hw);
}})();
"""
