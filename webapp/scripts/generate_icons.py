"""P5/PD-1 — gera os ícones PWA (192/512 PNG) SEM dependência nova.

Só stdlib (struct + zlib): desenha um ônibus simples (corpo dourado,
janelas, rodas e seta) sobre o fundo do tema (#0c0f14, cantos
arredondados transparentes) e escreve PNG RGBA válido.

Uso:  python scripts/generate_icons.py   (a partir de webapp/)
"""
import os
import struct
import zlib

# Tokens de tema (dark) de webapp/styles/globals.css
BG = (12, 15, 20, 255)      # --btn-bg / meta theme-color #0c0f14
GOLD = (212, 175, 122, 255)  # --gold-bright #d4af7a
DARK = (8, 9, 13, 255)       # --bg dark #08090d

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), os.pardir)


def inside_rounded_rect(x, y, x0, y0, x1, y1, r):
    """Ponto (x, y) dentro do retângulo arredondado [x0,y0]-[x1,y1].

    Dentro se estiver na faixa central (colunas/linhas fora do raio dos
    cantos) ou dentro do círculo de raio `r` de algum canto.
    """
    if not (x0 <= x <= x1 and y0 <= y <= y1):
        return False
    if x0 + r <= x <= x1 - r or y0 + r <= y <= y1 - r:
        return True
    for cx, cy in ((x0 + r, y0 + r), (x1 - r, y0 + r), (x0 + r, y1 - r), (x1 - r, y1 - r)):
        if (x - cx) ** 2 + (y - cy) ** 2 <= r * r:
            return True
    return False


def inside_circle(x, y, cx, cy, r):
    return (x - cx) ** 2 + (y - cy) ** 2 <= r * r


def draw_icon(size: int) -> list[bytes]:
    """Linhas size de RGBA (bytes); símbolo de ônibus + seta sobre o fundo do tema."""
    s = size
    rows = [bytearray(s * 4) for _ in range(s)]

    def put(x, y, color):
        if 0 <= x < s and 0 <= y < s:
            i = 4 * x
            rows[y][i : i + 4] = color  # bytes() de RGBA

    # ── fundo: quadrado arredondado cor do tema ──
    radius = s * 0.18
    for y in range(s):
        for x in range(s):
            if inside_rounded_rect(x, y, 0, 0, s - 1, s - 1, radius):
                put(x, y, BG)

    # ── seta "direção" (dourada) acima do ônibus ──
    arrow_y = int(0.24 * s)
    thick = max(1, int(0.02 * s))
    for x in range(int(0.30 * s), int(0.66 * s)):
        for t in range(thick):
            put(x, arrow_y - t, GOLD)
            put(x, arrow_y + t + 1, GOLD)
    head_x = int(0.66 * s)
    for d in range(int(0.07 * s)):
        for t in range(int(0.05 * s) + 1):
            put(head_x + d, arrow_y - d + t, GOLD)

    # ── corpo do ônibus (retângulo arredondado dourado) ──
    bx0, by0, bx1, by1 = int(0.22 * s), int(0.34 * s), int(0.78 * s), int(0.60 * s)
    for y in range(by0, by1 + 1):
        for x in range(bx0, bx1 + 1):
            if inside_rounded_rect(x, y, bx0, by0, bx1, by1, 0.05 * s):
                put(x, y, GOLD)

    # ── janelas (cor do fundo, recortando o corpo) ──
    for wx in (int(0.30 * s), int(0.48 * s)):
        wx1 = int(wx + 0.12 * s)
        for y in range(int(0.40 * s), int(0.48 * s) + 1):
            for x in range(wx, wx1 + 1):
                put(x, y, BG)

    # ── rodas: aro dourado + miolo escuro (tire com cubo) ──
    for wx in (int(0.36 * s), int(0.64 * s)):
        wy, wr = int(0.62 * s), int(0.085 * s)
        for y in range(wy - wr, wy + wr + 1):
            for x in range(wx - wr, wx + wr + 1):
                if inside_circle(x, y, wx, wy, wr):
                    put(x, y, GOLD)
        for y in range(wy - int(0.045 * s), wy + int(0.045 * s) + 1):
            for x in range(wx - int(0.045 * s), wx + int(0.045 * s) + 1):
                if inside_circle(x, y, wx, wy, int(0.045 * s)):
                    put(x, y, DARK)

    # ── linha do chão do veículo ──
    for x in range(bx0, bx1 + 1):
        put(x, int(0.68 * s), GOLD)

    return rows


def encode_png(size: int, rows: list[bytes]) -> bytes:
    raw = b"".join(b"\x00" + bytes(row) for row in rows)

    def chunk(tag: bytes, data: bytes) -> bytes:
        return (
            struct.pack(">I", len(data))
            + tag
            + data
            + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)
        )

    ihdr = struct.pack(">IIBBBBB", size, size, 8, 6, 0, 0, 0)  # 8-bit RGBA
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", ihdr)
        + chunk(b"IDAT", zlib.compress(raw, 9))
        + chunk(b"IEND", b"")
    )


def main() -> None:
    icons_dir = os.path.join(ROOT, "public", "icons")
    os.makedirs(icons_dir, exist_ok=True)
    for size in (192, 512):
        path = os.path.join(icons_dir, f"icon-{size}.png")
        with open(path, "wb") as fh:
            fh.write(encode_png(size, draw_icon(size)))
        print(f"gerado: {os.path.relpath(path, os.getcwd())} ({size}x{size})")


if __name__ == "__main__":
    main()
