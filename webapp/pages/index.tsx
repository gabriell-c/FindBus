import { useState, useEffect } from 'react';
import type { NextPage } from 'next';
import { CityInput } from '../components/CityInput';
import { Button } from '../components/Button';
import { ResultCard } from '../components/ResultCard';
import SkeletonCard from '../components/SkeletonCard';
import { DateGrid } from '../components/DateGrid';

const MapPin = ({ size = 18 }: { size?: number }) => (
  <svg xmlns="http://www.w3.org/2000/svg" width={size} height={size} fill="none" viewBox="0 0 24 24" stroke="currentColor" strokeWidth="2">
    <path d="M21 10c0 7-9 13-9 13S3 17 3 10a9 9 0 1118 0z" />
    <circle cx="12" cy="10" r="3" />
  </svg>
);

const Search = ({ size = 20 }: { size?: number }) => (
  <svg xmlns="http://www.w3.org/2000/svg" width={size} height={size} fill="none" viewBox="0 0 24 24" stroke="currentColor" strokeWidth="2">
    <circle cx="11" cy="11" r="8" />
    <line x1="21" y1="21" x2="16.65" y2="16.65" />
  </svg>
);

const ArrowRight = ({ size = 16 }: { size?: number }) => (
  <svg xmlns="http://www.w3.org/2000/svg" width={size} height={size} fill="none" viewBox="0 0 24 24" stroke="currentColor" strokeWidth="2">
    <line x1="5" y1="12" x2="19" y2="12" />
    <polyline points="12 5 19 12 12 19" />
  </svg>
);

const ArrowLeft = ({ size = 16 }: { size?: number }) => (
  <svg xmlns="http://www.w3.org/2000/svg" width={size} height={size} fill="none" viewBox="0 0 24 24" stroke="currentColor" strokeWidth="2">
    <line x1="19" y1="12" x2="5" y2="12" />
    <polyline points="12 19 5 12 12 5" />
  </svg>
);

const Swap = ({ size = 16 }: { size?: number }) => (
  <svg xmlns="http://www.w3.org/2000/svg" width={size} height={size} fill="none" viewBox="0 0 24 24" stroke="currentColor" strokeWidth="2">
    <polyline points="16 3 21 3 21 8" />
    <line x1="4" y1="20" x2="21" y2="3" />
    <polyline points="21 16 21 21 16 21" />
    <line x1="15" y1="15" x2="21" y2="21" />
    <line x1="4" y1="4" x2="9" y2="9" />
  </svg>
);

export default function Home() {
  const [origin, setOrigin] = useState('');
  const [destination, setDestination] = useState('');
  const [departureDate, setDepartureDate] = useState<string>(() => {
    const today = new Date();
    const year = today.getFullYear();
    const month = (today.getMonth() + 1).toString().padStart(2, '0');
    const day = today.getDate().toString().padStart(2, '0');
    return `${year}-${month}-${day}`;
  });
  const [returnDate, setReturnDate] = useState<string>('');
  const [roundTrip, setRoundTrip] = useState(false);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [results, setResults] = useState<any[]>([]);
  const [total, setTotal] = useState(0);
  const [page, setPage] = useState(1);
  const [pageSize] = useState(10);
  const [sort, setSort] = useState('price');
  const [companyFilter, setCompanyFilter] = useState('');
  const [hasSearched, setHasSearched] = useState(false);

  // Keyboard navigation - ESC to reset search
  useEffect(() => {
    const handleKeyDown = (e: KeyboardEvent) => {
      if (e.key === 'Escape' && results.length === 0 && !loading) {
        // If no results shown, clear search
        setOrigin('');
        setDestination('');
        setPage(1);
        setResults([]);
        setError(null);
      }
    };

    window.addEventListener('keydown', handleKeyDown);
    return () => window.removeEventListener('keydown', handleKeyDown);
  }, [loading, results]);

  const swapCities = () => {
    setOrigin(destination);
    setDestination(origin);
  };

  const toggleRoundTrip = () => {
    setRoundTrip(!roundTrip);
    if (!roundTrip && departureDate) {
      setReturnDate(departureDate);
    } else {
      setReturnDate('');
    }
  };

  const fetchTrips = async (pageOverride?: number, sortOverride?: string, companyFilterOverride?: string) => {
    const targetPage = pageOverride ?? page;
    const targetSort = sortOverride ?? sort;
    const targetCompany = companyFilterOverride ?? companyFilter;

    const isFirstPage = targetPage === 1;

    if (isFirstPage) {
      setLoading(true);
    }

    setError(null);
    setPage(targetPage);
    setSort(targetSort);
    setCompanyFilter(targetCompany);

    if (isFirstPage) {
      window.scrollTo({ top: 400, behavior: 'smooth' });
    }

    try {
      const requestBody: Record<string, string | undefined> = {
        origin,
        destination,
        date: departureDate,
      };

      if (roundTrip && returnDate) {
        requestBody.return_date = returnDate;
      }

      const url = new URL('http://127.0.0.1:8000/api/search');
      url.searchParams.set('page', String(targetPage));
      url.searchParams.set('pageSize', String(pageSize));
      url.searchParams.set('sort', targetSort);
      if (targetCompany) {
        url.searchParams.set('filterCompany', targetCompany);
      }

      const res = await fetch(url.toString(), {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(requestBody),
      });

      if (!res.ok) throw new Error('Falha ao buscar passagens no servidor');
      const data = await res.json();

      if (data.error) {
        setError(data.error);
        setResults([]);
        setTotal(0);
      } else {
        setResults(data.routes || []);
        setTotal(data.total || 0);
      }
    } catch (e: any) {
      setError(e.message || 'Erro de conexão com a API');
      setResults([]);
      setTotal(0);
    } finally {
      setLoading(false);
    }
  };

  const handleSearch = () => {
    if (!origin || !destination) {
      setError('Por favor, preencha origem e destino');
      return;
    }
    setPage(1);
    setHasSearched(true);
    fetchTrips(1, sort, companyFilter);
  };

  const handleKeyDown = (e: React.KeyboardEvent) => {
    if (e.key === 'Enter') {
      e.preventDefault();
      handleSearch();
    }
  };

  return (
    <div className="min-h-screen bg-slate-50">
      <div className="max-w-7xl mx-auto px-4 py-8">
        <h1 className="text-4xl font-bold text-slate-900 mb-2">Encontre a melhor passagem de ônibus</h1>
        <p className="text-slate-600 mb-8">Compare preços de múltiplas empresas e economize</p>

        <div className="bg-white rounded-2xl shadow-lg border border-slate-200 p-6 mb-8">
          <div className="flex flex-col gap-4" onKeyDown={handleKeyDown}>
            {/* Round Trip Toggle */}
            <div className="flex items-center justify-between">
              <button
                type="button"
                onClick={toggleRoundTrip}
                className={`flex items-center gap-2 px-4 py-2 rounded-lg font-medium transition-all ${
                  roundTrip ? 'bg-indigo-600 text-white' : 'bg-slate-100 text-slate-700 hover:bg-slate-200'
                }`}
              >
                <ArrowRight size={16} />
                <span>Voltar</span>
                <ArrowLeft size={16} />
              </button>
            </div>

            {/* City Inputs */}
            <div className="flex items-center gap-4">
              <div className="flex-1 relative">
                <CityInput
                  label="Origem"
                  value={origin}
                  onChange={(val) => setOrigin(val)}
                  placeholder="Ex: São Paulo"
                  icon={<MapPin />}
                />
              </div>

              <button
                type="button"
                onClick={swapCities}
                className="shrink-0 p-2 rounded-lg bg-slate-100 text-slate-700 hover:bg-slate-200 transition-colors mt-6"
              >
                <Swap size={20} />
              </button>

              <div className="flex-1 relative">
                <CityInput
                  label="Destino"
                  value={destination}
                  onChange={(val) => setDestination(val)}
                  placeholder="Ex: Curitiba"
                  icon={<MapPin />}
                />
              </div>
            </div>

            {/* Date Inputs */}
            <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
              <DateGrid
                onDateSelect={setDepartureDate}
                selectedDate={departureDate}
              />

              {roundTrip && (
                <>
                  <DateGrid
                    onDateSelect={setReturnDate}
                    selectedDate={returnDate}
                    label="Data de volta"
                    disabled={!departureDate}
                  />
                  {departureDate && new Date(returnDate) <= new Date(departureDate) && (
                    <p className="text-xs text-red-600">A data de volta deve ser posterior à data de ida</p>
                  )}
                </>
              )}
            </div>

            {/* Search Button */}
            <Button
              type="button"
              onClick={handleSearch}
              disabled={!origin || !destination || loading}
              loading={loading}
              className="w-full py-4 text-lg font-semibold"
            >
              <span className="mr-2"><Search size={20} /></span>
              {loading ? 'Buscando Passagens...' : 'Buscar Passagens'}
            </Button>
          </div>

          {/* Success Hero bg-white rounded-2xl p-8 -status border-slate-200 shadow-sm mb-6 flex items-center justify-between bg-gradient-to-r from-green-50 to-emerald-50 border-green-200">
              <div className="flex items-start gap-4">
                <div className="w-12 h-12 rounded-full bg-green-100 flex items-center justify-center flex-shrink-0">
                  <svg className="w-6 h-6 text-green-600" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                    <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M5 13l4 4L19 7" />
                  </svg>
                </div>
                <div>
                  <p className="text-lg font-semibold text-green-900">Disponibilidade encontrada</p>
                  <p className="text-sm text-green-700 mt-1">Encontramos {total} passagem{total !== 1 ? 'es' : ''} para sua cidade</p>
                </div>
              </div>
              {total > 0 && (
                <div className="px-4 py-2 bg-white rounded-lg shadow-sm border border-green-200">
                  <p className="text-sm font-medium text-green-800">
                    {results[0]?.price_brl && (
                      <span>Melhor preço: R${results[0].price_brl.toFixed(2)}</span>
                    )}
                  </p>
                </div>
              )}
            </div>

            {/* Error Message */}
          {error && (
            <div className="mt-4 p-6 bg-red-50 border border-red-200 rounded-lg text-red-700">
              <div className="flex items-start gap-3">
                <svg className="w-5 h-5 text-red-600 mt-0.5 flex-shrink-0" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                  <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M12 8v4m0 4h.01M21 12a9 9 0 11-18 0 9 9 0 0118 0z" />
                </svg>
                <div>
                  <p className="font-medium">Ocorreu um erro na busca</p>
                  <p className="text-sm mt-1 text-red-600">{error}</p>
                </div>
              </div>
            </div>
          )}
        </div>

        {/* Loading Indicator with improved UX */}
        {loading && (
          <div className="space-y-4 mb-8">
            <div className="bg-white rounded-2xl p-6 text-center border border-slate-200 shadow-sm mb-6">
              <div className="inline-block animate-spin rounded-full h-8 w-8 border-b-2 border-indigo-600 mb-2"></div>
              <p className="text-slate-700 font-bold">Buscando passagens em tempo real...</p>
              <p className="text-xs text-slate-500 mt-1">Comparando rotas diretas e calculando conexões mais baratas</p>
            </div>
            <div className="bg-white rounded-2xl p-6 mb-3 border border-slate-200 shadow-sm">
              <SkeletonCard />
            </div>
            <div className="bg-white rounded-2xl p-6 mb-3 border border-slate-200 shadow-sm">
              <SkeletonCard />
            </div>
            <div className="bg-white rounded-2xl p-6 border border-slate-200 shadow-sm">
              <SkeletonCard />
            </div>
          </div>
        )}

        {/* Results */}
        {!loading && results.length > 0 && (
          <div className="space-y-6">
            {/* Results Header */}
            <div className="flex items-center justify-between">
              <h2 className="text-2xl font-semibold text-slate-900">
                {total} passagem{total !== 1 ? 'es' : ''} encontrad{total !== 1 ? 'as' : 'a'}
              </h2>
              <div className="flex items-center gap-2">
                <select
                  value={sort}
                  onChange={(e) => {
                    setSort(e.target.value);
                    setPage(1);
                    fetchTrips(1, e.target.value, companyFilter);
                  }}
                  className="px-3 py-2 border border-slate-300 rounded-lg text-sm"
                >
                  <option value="price">Menor preço</option>
                  <option value="price_desc">Maior preço</option>
                  <option value="duration">Mais rápida (duração)</option>
                  <option value="departure">Partida mais cedo</option>
                  <option value="departure_desc">Partida mais tarde</option>
                  <option value="savings">Maior economia</option>
                </select>

                <select
                  value={companyFilter}
                  onChange={(e) => {
                    setCompanyFilter(e.target.value);
                    setPage(1);
                    fetchTrips(1, sort, e.target.value);
                  }}
                  className="px-3 py-2 border border-slate-300 rounded-lg text-sm"
                >
                  <option value="">Todas as empresas</option>
                  <option value="clickbus">ClickBus</option>
                  <option value="buser">Buser</option>
                  <option value="flixbus">FlixBus</option>
                  <option value="queropassagem">QueroPassagem</option>
                  <option value="deonibus">DeÔnibus</option>
                  <option value="buson">Buson</option>
                  <option value="blablacar">BlaBlaCar</option>
                  <option value="Cometa">Cometa</option>
                </select>
              </div>
            </div>

            {/* Results List */}
            <div className="space-y-4">
              {results.map((route, idx) => (
                <ResultCard key={`${route.booking_url}-${route.price_brl}-${route.origin_city}-${route.destination_city}-${idx}`} trip={route} />
              ))}
            </div>

            {/* Pagination */}
            {total > pageSize && (
              <div className="flex items-center justify-between pt-4 border-t border-slate-200">
                <span className="text-sm text-slate-600">
                  Página {page} de {Math.ceil(total / pageSize)} ({total} total)
                </span>
                <div className="flex gap-2">
                  <button
                    disabled={page <= 1}
                    onClick={() => {
                      const newPage = page - 1;
                      setPage(newPage);
                      fetchTrips(newPage, sort, companyFilter);
                      if (typeof window !== 'undefined') {
                        window.scrollTo({ top: 0, behavior: 'smooth' });
                      }
                    }}
                    className="px-4 py-2 bg-white border border-slate-200 text-slate-700 rounded-lg disabled:opacity-50 hover:bg-slate-50 font-medium"
                  >
                    Anterior
                  </button>
                  <button
                    disabled={page >= Math.ceil(total / pageSize)}
                    onClick={() => {
                      const newPage = page + 1;
                      setPage(newPage);
                      fetchTrips(newPage, sort, companyFilter);
                      if (typeof window !== 'undefined') {
                        window.scrollTo({ top: 0, behavior: 'smooth' });
                      }
                    }}
                    className="px-4 py-2 bg-white border border-slate-200 text-slate-700 rounded-lg disabled:opacity-50 hover:bg-slate-50 font-medium"
                  >
                    Próxima
                  </button>
                </div>
              </div>
            )}
          </div>
        )}

        {/* Empty State - quando há busca mas sem resultados */}
        {!loading && results.length === 0 && hasSearched && (
          <div className="bg-white rounded-2xl border border-slate-200 shadow-sm p-12 text-center">
            <div className="w-16 h-16 mx-auto mb-4 rounded-full bg-slate-100 flex items-center justify-center">
              <svg xmlns="http://www.w3.org/2000/svg" className="h-8 w-8 text-slate-400" fill="none" viewBox="0 0 24 24" stroke="currentColor" strokeWidth={2}>
                <path strokeLinecap="round" strokeLinejoin="round" d="M9.172 16.172a4 4 0 015.656 0M9 10h.01M15 10h.01M21 12a9 9 0 11-18 0 9 9 0 0118 0z" />
              </svg>
            </div>
            <h3 className="text-lg font-semibold text-slate-900 mb-2">Nenhuma passagem encontrada</h3>
            <p className="text-slate-500 mb-6">
              Não encontramos passagens para <span className="font-medium text-slate-700">{origin}</span>
              {' → '}
              <span className="font-medium text-slate-700">{destination}</span>
              {' na data '}
              <span className="font-medium text-slate-700">{new Date(departureDate + 'T00:00:00').toLocaleDateString('pt-BR')}</span>.
            </p>
            <div className="flex flex-col sm:flex-row items-center justify-center gap-3">
              <button
                onClick={() => {
                  setPage(1);
                  fetchTrips(1, sort, companyFilter);
                }}
                className="px-6 py-2.5 bg-indigo-600 text-white font-medium text-sm rounded-xl hover:bg-indigo-700 transition-all duration-200 flex items-center gap-2 shadow-sm hover:shadow"
              >
                <svg xmlns="http://www.w3.org/2000/svg" width="16" height="16" fill="none" viewBox="0 0 24 24" stroke="currentColor" strokeWidth={2}>
                  <polyline points="23 4 23 10 17 10" />
                  <polyline points="1 20 1 14 7 14" />
                  <path d="M3.51 9a9 9 0 0 1 14.85-3.36L23 10M1 14l4.64 4.36A9 9 0 0 0 20.49 15" />
                </svg>
                Buscar novamente
              </button>
              <button
                onClick={() => {
                  setOrigin('');
                  setDestination('');
                  setDepartureDate(() => {
                    const today = new Date();
                    const year = today.getFullYear();
                    const month = (today.getMonth() + 1).toString().padStart(2, '0');
                    const day = today.getDate().toString().padStart(2, '0');
                    return `${year}-${month}-${day}`;
                  });
                  setReturnDate('');
                  setCompanyFilter('');
                  setSort('price');
                  setPage(1);
                  setHasSearched(false);
                }}
                className="px-6 py-2.5 bg-slate-100 text-slate-700 font-medium text-sm rounded-xl hover:bg-slate-200 transition-all duration-200"
              >
                Limpar busca
              </button>
            </div>
            <p className="text-xs text-slate-400 mt-6">
              💡 Dica: tente buscar com datas próximas ou sem escala para mais opções.
            </p>
          </div>
        )}

        {/* Initial state - sem busca realizada */}
        {!loading && results.length === 0 && !hasSearched && (
          <div className="bg-white rounded-2xl border border-slate-200 shadow-sm p-12 text-center">
            <div className="w-20 h-20 mx-auto mb-6 rounded-2xl bg-gradient-to-br from-indigo-100 to-purple-100 flex items-center justify-center">
              <svg xmlns="http://www.w3.org/2000/svg" className="h-10 w-10 text-indigo-600" fill="none" viewBox="0 0 24 24" stroke="currentColor" strokeWidth={1.5}>
                <path strokeLinecap="round" strokeLinejoin="round" d="M8 7h12m0 0l-4-4m4 4l-4 4m0 6H4m0 0l4 4m-4-4l4-4" />
              </svg>
            </div>
            <h2 className="text-2xl font-bold text-slate-900 mb-3">Encontre a melhor passagem de ônibus</h2>
            <p className="text-slate-500 max-w-md mx-auto mb-8">
              Compare preços de múltiplas empresas e economize. Preencha a origem, destino e data para começar.
            </p>
            <div className="grid grid-cols-1 sm:grid-cols-3 gap-4 max-w-2xl mx-auto text-left">
              <div className="flex items-start gap-3 p-4 bg-slate-50 rounded-xl">
                <div className="w-8 h-8 rounded-lg bg-indigo-100 flex items-center justify-center flex-shrink-0">
                  <span className="text-indigo-600 font-bold text-sm">1</span>
                </div>
                <div>
                  <p className="font-medium text-slate-900">Escolha as cidades</p>
                  <p className="text-sm text-slate-500">Origem e destino</p>
                </div>
              </div>
              <div className="flex items-start gap-3 p-4 bg-slate-50 rounded-xl">
                <div className="w-8 h-8 rounded-lg bg-purple-100 flex items-center justify-center flex-shrink-0">
                  <span className="text-purple-600 font-bold text-sm">2</span>
                </div>
                <div>
                  <p className="font-medium text-slate-900">Selecione a data</p>
                  <p className="text-sm text-slate-500">Ida e volta</p>
                </div>
              </div>
              <div className="flex items-start gap-3 p-4 bg-slate-50 rounded-xl">
                <div className="w-8 h-8 rounded-lg bg-emerald-100 flex items-center justify-center flex-shrink-0">
                  <span className="text-emerald-600 font-bold text-sm">3</span>
                </div>
                <div>
                  <p className="font-medium text-slate-900">Compare e economize</p>
                  <p className="text-sm text-slate-500">Melhores preços</p>
                </div>
              </div>
            </div>
          </div>
        )}
      </div>
    </div>
  );
}
