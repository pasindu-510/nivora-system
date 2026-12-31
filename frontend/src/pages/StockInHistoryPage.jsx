import { useEffect, useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import { branchesApi, stockInsApi, suppliersApi } from '../api/endpoints.js';
import { qk } from '../api/queryKeys.js';
import { apiErrorMessage } from '../api/client.js';
import { useAuth } from '../context/AuthContext.jsx';
import { formatDateTime, formatLKR, toDateInputValue } from '../utils/format.js';
import { ROLES } from '../utils/permissions.js';
import useDocumentTitle from '../hooks/useDocumentTitle.js';
import { useApiMutation } from '../hooks/useApiMutation.js';
import PageHeader from '../components/PageHeader.jsx';
import DataTable from '../components/DataTable.jsx';
import Modal from '../components/Modal.jsx';
import FormField from '../components/FormField.jsx';
import EntryDateField from '../components/EntryDateField.jsx';

const LOOKUP = { page_size: 100 };
const PAGE_SIZE = 20;
const SOURCES = { PURCHASE: 'Purchase', OPENING: 'Opening stock' };

/** Text searches, one per field; the keys are the API's query params. */
const SEARCHES = {
  item_code: 'Product code',
  item_name: 'Product name',
  order_no: 'Order no.',
  reference: 'Receipt no.',
};
const NO_SEARCH = { item_code: '', item_name: '', order_no: '', reference: '' };
const NO_FILTERS = { branch: '', supplier: '', source: '', from: '', to: '' };

/** A correction changes stock, costs, payables and past profit. */
const AFFECTED = [
  qk.items.root,
  qk.stock.root,
  qk.purchases.root,
  qk.suppliers.root,
  qk.sales.root,
  qk.finance.root,
  qk.reports.root,
  ['dashboard'],
  ['activity-logs'],
];

const rowsOf = (query) => (query.data && query.data.results) || [];

function errorText(error) {
  const data = error?.response?.data;
  const first = data && typeof data === 'object' ? Object.values(data)[0] : null;
  const message = Array.isArray(first) ? first[0] : first;
  return typeof message === 'string' ? message : apiErrorMessage(error);
}

function useLookup(key, api) {
  return useQuery({
    queryKey: key,
    queryFn: async () => (await api.list(LOOKUP)).data,
    staleTime: 5 * 60 * 1000,
  });
}

function EditModal({ row, suppliers, onClose }) {
  const originalDate = toDateInputValue(row.received_at);
  const [quantity, setQuantity] = useState(String(row.quantity));
  const [unitCost, setUnitCost] = useState(String(row.unit_cost));
  const [date, setDate] = useState(originalDate);
  const [supplier, setSupplier] = useState(row.supplier ? String(row.supplier) : '');
  const [error, setError] = useState('');

  const save = useApiMutation((data) => stockInsApi.update(row.id, data), {
    invalidates: AFFECTED,
  });

  async function handleSubmit(event) {
    event.preventDefault();
    setError('');
    const changes = {};
    if (Number(quantity) !== row.quantity) {
      if (!(Number.isInteger(Number(quantity)) && Number(quantity) >= 1)) {
        setError('Quantity must be a whole number of 1 or more.');
        return;
      }
      changes.quantity = Number(quantity);
    }
    if (unitCost.trim() === '' || !(Number(unitCost) >= 0)) {
      setError('Enter a unit cost of 0 or more.');
      return;
    }
    if (Number(unitCost) !== Number(row.unit_cost)) changes.unit_cost = unitCost;
    if (date && date !== originalDate) changes.received_date = date;
    if (supplier && Number(supplier) !== row.supplier) changes.supplier = Number(supplier);
    if (!Object.keys(changes).length) {
      onClose();
      return;
    }
    try {
      await save.mutateAsync(changes);
      onClose();
    } catch (err) {
      setError(errorText(err));
    }
  }

  return (
    <Modal
      open
      onClose={onClose}
      title="Edit stock in"
      description={`${row.item_code} — ${row.item_name} · ${row.branch_name}`}
    >
      <form onSubmit={handleSubmit} noValidate className="space-y-4">
        <p className="rounded-control border border-amber-200 bg-amber-50 px-3.5 py-3 text-sm text-amber-800">
          Changing the cost, or reducing the quantity below the {row.used} unit(s) already used,
          changes the profit of past sales.
        </p>
        {error ? (
          <p className="text-sm font-medium text-rose-600" role="alert">
            {error}
          </p>
        ) : null}
        <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
          <FormField label="Quantity">
            <input
              className="input"
              type="number"
              min="1"
              step="1"
              aria-label="Quantity"
              value={quantity}
              onChange={(event) => setQuantity(event.target.value)}
            />
          </FormField>
          <FormField label="Unit cost">
            <input
              className="input"
              type="number"
              min="0"
              step="0.01"
              aria-label="Unit cost"
              value={unitCost}
              onChange={(event) => setUnitCost(event.target.value)}
            />
          </FormField>
          <EntryDateField label="Received date" value={date} onChange={setDate} />
          {row.supplier ? (
            <FormField label="Supplier" hint="Applies to the whole purchase and its payments.">
              <select
                className="input"
                aria-label="Supplier"
                value={supplier}
                onChange={(event) => setSupplier(event.target.value)}
              >
                {suppliers.map((option) => (
                  <option key={option.id} value={option.id}>
                    {option.name}
                  </option>
                ))}
              </select>
            </FormField>
          ) : null}
        </div>
        <div className="flex justify-end gap-2 border-t border-slate-200 pt-4">
          <button type="button" className="btn-secondary" onClick={onClose}>
            Cancel
          </button>
          <button type="submit" className="btn-primary" disabled={save.isPending}>
            {save.isPending ? 'Saving...' : 'Save changes'}
          </button>
        </div>
      </form>
    </Modal>
  );
}

function DeleteModal({ row, onClose }) {
  const [error, setError] = useState('');
  const remove = useApiMutation(() => stockInsApi.remove(row.id), { invalidates: AFFECTED });

  async function handleDelete() {
    setError('');
    try {
      await remove.mutateAsync();
      onClose();
    } catch (err) {
      setError(errorText(err));
    }
  }

  return (
    <Modal
      open
      onClose={onClose}
      title="Delete this stock in?"
      description={`${row.quantity} × ${row.item_code} at ${row.branch_name}`}
      size="sm"
      footer={
        <>
          <button type="button" className="btn-secondary" onClick={onClose}>
            Cancel
          </button>
          <button
            type="button"
            className="btn-danger"
            onClick={handleDelete}
            disabled={remove.isPending}
          >
            {remove.isPending ? 'Deleting...' : 'Delete'}
          </button>
        </>
      }
    >
      <p className="text-sm text-slate-600">
        The stock is taken out again.
        {row.used > 0
          ? ` ${row.used} unit(s) already used move to other batches, which changes the profit of past sales.`
          : ''}
      </p>
      {error ? (
        <p className="mt-3 text-sm font-medium text-rose-600" role="alert">
          {error}
        </p>
      ) : null}
    </Modal>
  );
}

export default function StockInHistoryPage() {
  useDocumentTitle('Stock In History');
  const { user } = useAuth();
  const canEdit = user?.role === ROLES.BUSINESS_ADMIN;

  const [filters, setFilters] = useState(NO_FILTERS);
  const [search, setSearch] = useState(NO_SEARCH);
  const [debouncedSearch, setDebouncedSearch] = useState(NO_SEARCH);
  const [page, setPage] = useState(1);
  const [editing, setEditing] = useState(null);
  const [deleting, setDeleting] = useState(null);

  // Wait for a pause in typing before asking the server.
  useEffect(() => {
    const timer = window.setTimeout(() => {
      setDebouncedSearch(search);
      setPage(1);
    }, 300);
    return () => window.clearTimeout(timer);
  }, [search]);

  const branches = rowsOf(useLookup(qk.branches.list(LOOKUP), branchesApi));
  const suppliers = rowsOf(useLookup(qk.suppliers.list(LOOKUP), suppliersApi));

  const params = { page, page_size: PAGE_SIZE };
  Object.entries({ ...filters, ...debouncedSearch }).forEach(([key, value]) => {
    if (value.trim()) params[key] = value.trim();
  });
  const hasFilter = Object.values({ ...filters, ...search }).some((value) => value.trim());
  const query = useQuery({
    queryKey: qk.stock.history(params),
    queryFn: async () => (await stockInsApi.list(params)).data,
    staleTime: 0,
  });
  const rows = rowsOf(query);
  const pages = Math.max(1, Math.ceil((query.data?.count || 0) / PAGE_SIZE));

  const setFilter = (key) => (event) => {
    setFilters((current) => ({ ...current, [key]: event.target.value }));
    setPage(1);
  };

  function clearFilters() {
    setFilters(NO_FILTERS);
    setSearch(NO_SEARCH);
    setDebouncedSearch(NO_SEARCH);
    setPage(1);
  }

  const select = (key, label, options) => (
    <select
      className="input w-full sm:max-w-[12rem]"
      aria-label={label}
      value={filters[key]}
      onChange={setFilter(key)}
    >
      <option value="">{label}</option>
      {options.map(([value, text]) => (
        <option key={value} value={value}>
          {text}
        </option>
      ))}
    </select>
  );

  const columns = [
    { key: 'received_at', header: 'Received', render: (row) => formatDateTime(row.received_at) },
    {
      key: 'item',
      header: 'Product',
      render: (row) => (
        <div className="min-w-0">
          <span className="block font-semibold text-slate-900">{row.item_code}</span>
          <span className="block truncate text-xs text-slate-500">{row.item_name}</span>
        </div>
      ),
    },
    { key: 'branch_name', header: 'Branch' },
    {
      key: 'source',
      header: 'Source',
      render: (row) => (
        <div>
          <span className="block">{row.supplier_name || SOURCES[row.source]}</span>
          <span className="block text-xs text-slate-500">
            {[row.order_no, row.order_no ? row.reference : ''].filter(Boolean).join(' · ')}
          </span>
        </div>
      ),
    },
    {
      key: 'quantity',
      header: 'Quantity',
      align: 'right',
      render: (row) =>
        row.quantity === 0 ? (
          <span className="badge bg-rose-50 text-rose-600">Removed</span>
        ) : (
          <div>
            <span className="block font-semibold text-slate-900">{row.quantity}</span>
            <span className="block text-xs text-slate-500">{row.used} used</span>
          </div>
        ),
    },
    {
      key: 'unit_cost',
      header: 'Unit cost',
      align: 'right',
      render: (row) => formatLKR(row.unit_cost),
    },
    {
      key: 'total_cost',
      header: 'Total',
      align: 'right',
      render: (row) => formatLKR(row.total_cost),
    },
  ];
  if (canEdit) {
    columns.push({
      key: 'actions',
      header: 'Actions',
      align: 'right',
      render: (row) =>
        row.quantity === 0 ? null : (
          <div className="flex justify-end gap-2">
            <button
              type="button"
              className="btn-secondary px-2.5 py-1 text-xs"
              onClick={() => setEditing(row)}
            >
              Edit
            </button>
            <button
              type="button"
              className="btn-danger px-2.5 py-1 text-xs"
              onClick={() => setDeleting(row)}
            >
              Delete
            </button>
          </div>
        ),
    });
  }

  return (
    <div className="space-y-6">
      <PageHeader
        title="Stock In History"
        description={
          canEdit
            ? 'Every purchase and opening stock entry. Fix or remove wrong ones here.'
            : 'Every purchase and opening stock entry.'
        }
      />

      {query.isError ? (
        <div
          className="rounded-control border border-amber-200 bg-amber-50 px-4 py-3 text-sm font-medium text-amber-800"
          role="alert"
        >
          Could not load stock-ins — {errorText(query.error)}
        </div>
      ) : null}

      <div className="flex flex-col gap-2 sm:flex-row sm:flex-wrap sm:items-center">
        {Object.entries(SEARCHES).map(([key, label]) => (
          <input
            key={key}
            className="input w-full sm:max-w-[12rem]"
            type="search"
            placeholder={label}
            aria-label={`Search by ${label.toLowerCase()}`}
            value={search[key]}
            onChange={(event) => {
              const { value } = event.target;
              setSearch((current) => ({ ...current, [key]: value }));
            }}
          />
        ))}
        {select('branch', 'All branches', branches.map((b) => [b.id, b.name]))}
        {select('supplier', 'All suppliers', suppliers.map((s) => [s.id, s.name]))}
        {select('source', 'All sources', Object.entries(SOURCES))}
        {['from', 'to'].map((key) => (
          <label key={key} className="flex items-center gap-2 text-sm text-slate-600">
            {key === 'from' ? 'From' : 'To'}
            <input
              className="input"
              type="date"
              value={filters[key]}
              onChange={setFilter(key)}
            />
          </label>
        ))}
        {hasFilter ? (
          <button type="button" className="btn-secondary" onClick={clearFilters}>
            Clear filters
          </button>
        ) : null}
      </div>

      <DataTable
        columns={columns}
        rows={rows}
        loading={query.isPending}
        caption="Past stock-ins with quantity, cost and supplier"
        emptyTitle={hasFilter ? 'No stock-ins match these filters' : 'No stock-ins found'}
        emptyDescription={
          hasFilter
            ? 'Try clearing one or more filters.'
            : 'Purchases and opening stock will appear here.'
        }
      />

      {pages > 1 ? (
        <div className="flex items-center justify-between gap-3 text-sm text-slate-600">
          <button
            type="button"
            className="btn-secondary"
            disabled={page <= 1}
            onClick={() => setPage(page - 1)}
          >
            Newer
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
            Older
          </button>
        </div>
      ) : null}

      {editing ? (
        <EditModal row={editing} suppliers={suppliers} onClose={() => setEditing(null)} />
      ) : null}
      {deleting ? <DeleteModal row={deleting} onClose={() => setDeleting(null)} /> : null}
    </div>
  );
}
