import { useState } from 'react';
import type { NextPage } from 'next';
import { Input } from '../components/Input';
import { Button } from '../components/Button';
import { ResultCard } from '../components/ResultCard';
import { DateGrid } from '../components/DateGrid';

const MapPin = ({ size = 18 }: { size?: number }) => (
  <svg xmlns="http://www.w3.org/2000/svg" width={size} height={size} fill="none" viewBox="0 0 24 24" stroke="currentColor" strokeWidth="2">
    <path d="M21 10c0 7-9 13-9 13S3 17 3 10a9 9 0 1118 0z" />
    <circle cx="12" cy="10" r="3" />
  </svg>
);

const Calendar = ({ size = 18 }: { size?: number }) => (
  <svg xmlns="http://www.w3.org/2000/svg" width={size} height={size} fill="none" viewBox="0 0 24 24" stroke="currentColor" strokeWidth="2">
    <rect x="3" y="4" width="18" height="18" rx="2" ry="2" />
    <line x1="16" y1="2" x2="16" y2="6" />
    <line x1="8" y1="2" x2="8" y2="6" />
    <line x1="3" y1="10" x2="21" y2="10" />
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
  const [departureDate, setDepartureDate] = useState<string>('');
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
    setLoading(true);
    setError(null);
    setPage(pageOverride || page);
    setSort(sortOverride || sort);
    setCompanyFilter(companyFilterOverride || companyFilter);

    try {
      const requestBody: Record<string, string | undefined> = {
        origin,
        destination,
        date: departureDate,
      };

      if (roundTrip && returnDate) {
        requestBody.return_date = returnDate;
      }

      const url = new URL('http://localhost:8002/api/search');
      url.searchParams.set('page', String(page));
      url.searchParams.set('pageSize', String(pageSize));
      url.searchParams.set('sort', sort);
      if (companyFilterOverride || companyFilter) {
        url.searchParams.set('filterCompany', companyFilterOverride || companyFilter);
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
    } catch (e) {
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
    fetchTrips(1, sort, companyFilter);
  };

  if (loading && results.length === 0) {
    return (
      <div className="min-h-screen bg-slate-50 flex items-center justify-center">
        <div className="text-center">
          <div className="inline-block animate-spin rounded-full h-12 w-12 border-b-2 border-indigo-600 mb-4"></div>
          <p className="text-slate-600 text-lg">Buscando passagens...</p>
        </div>
      </div>
    );
  }

  return (
    <div className="min-h-screen bg-slate-50">
      <div className="max-w-7xl mx-auto px-4 py-8">
        <h1 className="text-4xl font-bold text-slate-900 mb-2">Encontre a melhor passagem de ônibus</h1>
        <p className="text-slate-600 mb-8">Compare preços de múltiplas empresas e economize</p>

        <div className="bg-white rounded-2xl shadow-lg border border-slate-200 p-6 mb-8">
          <div className="flex flex-col gap-4">
            {/* Round Trip Toggle */}
            <div className="flex items-center justify-between">
              <button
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
              <div className="flex-1">
                <Input
                  label="Origem"
                  value={origin}
                  onChange={(e) => setOrigin(e.target.value)}
                  placeholder="Ex: São Paulo"
                  icon={<MapPin />}
                />
              </div>

              <button
                onClick={swapCities}
                className="shrink-0 p-2 rounded-lg bg-slate-100 text-slate-700 hover:bg-slate-200 transition-colors"
              >
                <Swap size={20} />
              </button>

              <div className="flex-1">
                <Input
                  label="Destino"
                  value={destination}
                  onChange={(e) => setDestination(e.target.value)}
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
              onClick={handleSearch}
              disabled={!origin || !destination || loading}
              className="w-full py-4 text-lg font-semibold"
            >
              <span className="mr-2"><Search size={20} /></span>
              Buscar Passagens
            </Button>
          </div>

          {/* Error Message */}
          {error && (
            <div className="mt-4 p-4 bg-red-50 border border-red-200 rounded-lg text-red-700">
              {error}
            </div>
          )}
        </div>

        {/* Results */}
        {results.length > 0 && (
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
                  <option value="price">Preço (menor)</option>
                  <option value="duration">Duração (menor)</option>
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
                  <option value="Cometa">Cometa</option>
                  <option value="Buser">Buser</option>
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
      </div>
    </div>
  );
}