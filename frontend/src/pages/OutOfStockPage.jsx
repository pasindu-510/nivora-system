import { useEffect, useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import { brandsApi, categoriesApi, itemsApi, suppliersApi } from '../api/endpoints.js';
import { qk } from '../api/queryKeys.js';
import { apiErrorMessage } from '../api/client.js';
import { formatLKR } from '../utils/format.js';
import useDocumentTitle from '../hooks/useDocumentTitle.js';
import PageHeader from '../components/PageHeader.jsx';
import DataTable from '../components/DataTable.jsx';

const PAGE_SIZE = 20;
const LOOKUP = { page_size: 100 };

function useOptions(key, api) {
  const query = useQuery({
    queryKey: key,
    queryFn: async () => (await api.list(LOOKUP)).data,
    staleTime: 5 * 60 * 1000,
  });
  return query.data?.results || [];
}

const columns = [
  {
    key: 'name',
    header: 'Product',
    render: (row) => (
      <div className="min-w-0">
        <span className="block font-semibold text-slate-900">{row.code}</span>
        <span className="block truncate text-xs text-slate-500">{row.name}</span>
      </div>
    ),
  },
  { key: 'category_name', header: 'Category', render: (row) => row.category_name || '—' },
  { key: 'brand_name', header: 'Brand', render: (row) => row.brand_name || '—' },
  {
    key: 'stock_quantity',
    header: 'Stock',
    align: 'right',
    render: (row) => (
      <span
        className={`badge ${
          row.stock_quantity <= 0 ? 'bg-rose-50 text-rose-600' : 'bg-amber-50 text-amber-700'
        }`}
      >
        {row.stock_quantity}
      </span>
    ),
  },
  {
    key: 'branch_stock',
    header: 'By branch',
    render: (row) =>
      (row.branch_stock || []).map((b) => `${b.branch_name}: ${b.quantity}`).join(', ') || '—',
  },
  {
    key: 'selling_price',
    header: 'Selling price',
    align: 'right',
    render: (row) => formatLKR(row.selling_price),
  },
];

/** /stock/out — products that were stocked in before and are now at or below a count. */
export default function OutOfStockPage() {
  useDocumentTitle('Out of Stock');

  const [maxStock, setMaxStock] = useState('0');
  const [search, setSearch] = useState('');
  const [debounced, setDebounced] = useState('');
  const [page, setPage] = useState(1);
  const [filters, setFilters] = useState({ supplier: '', brand: '', category: '' });

  const dropdowns = [
    ['supplier', 'All suppliers', useOptions(qk.suppliers.list(LOOKUP), suppliersApi)],
    ['brand', 'All brands', useOptions(qk.brands.list(LOOKUP), brandsApi)],
    ['category', 'All categories', useOptions(qk.categories.list(LOOKUP), categoriesApi)],
  ];

  useEffect(() => {
    const timer = setTimeout(() => {
      setDebounced(search.trim());
      setPage(1);
    }, 300);
    return () => clearTimeout(timer);
  }, [search]);

  // An empty box means the default, 0.
  const limit = /^\d+$/.test(maxStock) ? Number(maxStock) : 0;
  const params = {
    stocked: true,
    max_stock: limit,
    is_active: true,
    ordering: 'stock_quantity,name',
    q: debounced || undefined,
    page,
    page_size: PAGE_SIZE,
  };
  Object.entries(filters).forEach(([key, value]) => {
    if (value) params[key] = value;
  });
  const query = useQuery({
    queryKey: qk.items.list(params),
    queryFn: async () => (await itemsApi.list(params)).data,
    staleTime: 0,
  });
  const rows = query.data?.results || [];
  const count = query.data?.count || 0;
  const pages = Math.max(1, Math.ceil(count / PAGE_SIZE));

  return (
    <div className="space-y-6">
      <PageHeader
        title="Out of Stock"
        description={
          query.isPending
            ? 'Loading products...'
            : `${count} stocked product(s) with ${limit === 0 ? 'no stock left' : `${limit} or fewer in stock`}`
        }
      />

      {query.isError ? (
        <div
          className="rounded-control border border-amber-200 bg-amber-50 px-4 py-3 text-sm font-medium text-amber-800"
          role="alert"
        >
          Could not load products — {apiErrorMessage(query.error)}
        </div>
      ) : null}

      <div className="flex flex-col gap-2 sm:flex-row sm:flex-wrap sm:items-center">
        <label className="flex items-center gap-2 text-sm font-medium text-slate-700">
          Stock at most
          <input
            className="input w-24"
            type="number"
            min="0"
            step="1"
            value={maxStock}
            onChange={(event) => {
              setMaxStock(event.target.value);
              setPage(1);
            }}
          />
        </label>
        <input
          className="input w-full sm:max-w-xs"
          type="search"
          placeholder="Search code or name"
          aria-label="Search products"
          value={search}
          onChange={(event) => setSearch(event.target.value)}
        />
        {dropdowns.map(([key, label, options]) => (
          <select
            key={key}
            className="input w-full sm:max-w-[12rem]"
            aria-label={label}
            value={filters[key]}
            onChange={(event) => {
              setFilters((current) => ({ ...current, [key]: event.target.value }));
              setPage(1);
            }}
          >
            <option value="">{label}</option>
            {options.map((option) => (
              <option key={option.id} value={option.id}>
                {option.name}
              </option>
            ))}
          </select>
        ))}
      </div>

      <DataTable
        columns={columns}
        rows={rows}
        loading={query.isPending}
        caption="Previously stocked products at or below the chosen stock count"
        emptyTitle="No products found"
        emptyDescription="No stocked product matches the stock count and filters."
      />

      {pages > 1 ? (
        <div className="flex items-center justify-between gap-3 text-sm text-slate-600">
          <button
            type="button"
            className="btn-secondary"
            disabled={page <= 1}
            onClick={() => setPage(page - 1)}
          >
            Previous
          </button>
          <span>
            Page {page} of {pages}
          </span>
          <button
            type="button"
            className="btn-secondary"
            disabled={page >= pages}
            onClick={() => setPage(page + 1)}
          >
            Next
          </button>
        </div>
      ) : null}
    </div>
  );
}
