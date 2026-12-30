import { useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import { branchesApi, cashCountsApi } from '../api/endpoints.js';
import { qk } from '../api/queryKeys.js';
import { apiErrorMessage } from '../api/client.js';
import { useAuth } from '../context/AuthContext.jsx';
import useDocumentTitle from '../hooks/useDocumentTitle.js';
import { useApiMutation } from '../hooks/useApiMutation.js';
import { formatDate, formatLKR } from '../utils/format.js';
import { ADMIN_MANAGER, canAccess } from '../utils/permissions.js';
import { DepositForm, SavedDeposits } from '../components/CashDeposits.jsx';
import DataTable from '../components/DataTable.jsx';
import EntryDateField, { pastDate, useBackdate } from '../components/EntryDateField.jsx';
import FormField from '../components/FormField.jsx';
import PageHeader from '../components/PageHeader.jsx';

const NOTES = [5000, 2000, 1000, 500, 100, 50, 20, 10];
const MAX_NOTES = 100000;
const LOOKUP = { page_size: 100 };

const columns = [
  { key: 'date', header: 'Date', render: (row) => formatDate(row.date) },
  {
    key: 'user',
    header: 'Employee',
    render: (row) => (
      <span className="font-semibold text-slate-900">{row.full_name || row.username}</span>
    ),
  },
  { key: 'branch_name', header: 'Branch' },
  ...NOTES.map((note) => ({ key: `note_${note}`, header: String(note), align: 'right' })),
  {
    key: 'total',
    header: 'Total',
    align: 'right',
    render: (row) => (
      <span className="whitespace-nowrap font-semibold text-slate-900">{formatLKR(row.total)}</span>
    ),
  },
];

/** The note quantities of one count. Remounted (by key) for each branch and day. */
function NotesForm({ existing, saving, onSave }) {
  const [counts, setCounts] = useState(() =>
    Object.fromEntries(
      NOTES.map((note) => [note, existing?.[`note_${note}`] ? String(existing[`note_${note}`]) : '']),
    ),
  );
  const total = NOTES.reduce((sum, note) => sum + note * Number(counts[note] || 0), 0);
  const tooMany = NOTES.some((note) => Number(counts[note] || 0) > MAX_NOTES);

  function handleSubmit(event) {
    event.preventDefault();
    onSave(Object.fromEntries(NOTES.map((note) => [`note_${note}`, Number(counts[note] || 0)])));
  }

  return (
    <form onSubmit={handleSubmit} noValidate>
      <table className="w-full max-w-lg text-sm">
        <thead>
          <tr className="text-xs font-semibold uppercase tracking-wide text-slate-500">
            <th scope="col" className="py-2 text-left">Note</th>
            <th scope="col" className="py-2 text-left">How many</th>
            <th scope="col" className="py-2 text-right">Amount</th>
          </tr>
        </thead>
        <tbody className="divide-y divide-slate-100">
          {NOTES.map((note) => (
            <tr key={note}>
              <th scope="row" className="py-1.5 text-left font-semibold tabular-nums text-slate-900">
                {note}
              </th>
              <td className="py-1.5 pr-3">
                <input
                  className="input w-28"
                  type="text"
                  inputMode="numeric"
                  autoComplete="off"
                  aria-label={`Number of ${note} notes`}
                  placeholder="0"
                  maxLength={6}
                  value={counts[note]}
                  onChange={(event) => {
                    const value = event.target.value.replace(/\D/g, '');
                    setCounts((current) => ({ ...current, [note]: value }));
                  }}
                />
              </td>
              <td className="py-1.5 text-right tabular-nums text-slate-700">
                {formatLKR(note * Number(counts[note] || 0))}
              </td>
            </tr>
          ))}
        </tbody>
        <tfoot>
          <tr className="border-t-2 border-slate-200 text-base font-bold text-slate-900">
            <th scope="row" colSpan={2} className="py-3 text-left">Total cash</th>
            <td className="py-3 text-right tabular-nums">{formatLKR(total)}</td>
          </tr>
        </tfoot>
      </table>
      {tooMany ? (
        <p className="mb-3 text-sm font-medium text-rose-600" role="alert">
          A note count cannot be more than {MAX_NOTES.toLocaleString('en-LK')}.
        </p>
      ) : null}
      <button type="submit" className="btn-primary" disabled={saving || tooMany}>
        {saving ? 'Saving...' : existing ? 'Update count' : 'Save count'}
      </button>
    </form>
  );
}

/** Saved counts and deposits: a cashier sees their own, managers and admins everyone's. */
function SavedCounts({ today, seesAll, branches }) {
  const [from, setFrom] = useState('');
  const [to, setTo] = useState('');
  const [branch, setBranch] = useState('');

  const params = { from: from || today, to: to || today, branch: branch || undefined };
  const query = useQuery({
    queryKey: qk.finance.cashCounts(params),
    queryFn: async () => (await cashCountsApi.list(params)).data,
    staleTime: 0,
  });

  return (
    <section className="space-y-3">
      <h2 className="text-base font-bold text-slate-900">
        {seesAll ? 'Saved counts' : 'My saved counts'}
      </h2>
      <div className="flex flex-col gap-2 sm:flex-row sm:flex-wrap sm:items-center">
        {[
          ['From', params.from, setFrom],
          ['To', params.to, setTo],
        ].map(([label, value, set]) => (
          <label key={label} className="flex items-center gap-2 text-sm text-slate-600">
            {label}
            <input
              className="input"
              type="date"
              value={value}
              max={today}
              onChange={(event) => set(event.target.value)}
            />
          </label>
        ))}
        <select
          className="input w-full sm:max-w-[14rem]"
          aria-label="Filter by branch"
          value={branch}
          onChange={(event) => setBranch(event.target.value)}
        >
          <option value="">All branches</option>
          {branches.map((row) => (
            <option key={row.id} value={row.id}>
              {row.name}
            </option>
          ))}
        </select>
      </div>

      {query.isError ? (
        <p className="card p-5 text-sm font-medium text-rose-600" role="alert">
          {[].concat(query.error?.response?.data?.to || apiErrorMessage(query.error)).join(' ')}
        </p>
      ) : (
        <>
          <DataTable
            columns={columns}
            rows={query.data?.results || []}
            loading={query.isPending}
            caption="Notes counted per employee, branch and day"
            emptyTitle="No cash counts"
            emptyDescription="Nothing was counted in these dates."
          />
          {query.data?.results.length ? (
            <p className="text-right text-sm font-bold text-slate-900">
              Total: {formatLKR(query.data.total)}
            </p>
          ) : null}
        </>
      )}

      <h2 className="pt-3 text-base font-bold text-slate-900">
        {seesAll ? 'Bank deposits' : 'My bank deposits'}
      </h2>
      <SavedDeposits params={params} canRemove={seesAll} />
    </section>
  );
}

/** /cash-count — each user counts the notes they hold at the end of the day. */
export default function CashCountPage() {
  useDocumentTitle('Cash Count');
  const { user } = useAuth();
  const { today, allowed: canBackdate } = useBackdate();
  const [date, setDate] = useState('');
  const [chosenBranch, setChosenBranch] = useState('');
  const [message, setMessage] = useState('');
  const [error, setError] = useState('');

  const branchesQuery = useQuery({
    queryKey: qk.branches.list(LOOKUP),
    queryFn: async () => (await branchesApi.list(LOOKUP)).data,
  });
  const branches = branchesQuery.data?.results || [];
  const active = branches.filter((row) => row.is_active);
  const home = active.find((row) => row.id === user.branch) || active[0];
  const branchId = chosenBranch || (home ? String(home.id) : '');

  const backDate = canBackdate ? pastDate(date, today) : undefined;
  const day = backDate || today;
  const mineParams = { from: day, to: day, branch: branchId, user: user.id };
  const mineQuery = useQuery({
    queryKey: qk.finance.cashCounts(mineParams),
    queryFn: async () => (await cashCountsApi.list(mineParams)).data,
    enabled: Boolean(branchId),
    staleTime: 0,
    // A background refresh must not replace figures being typed.
    refetchOnWindowFocus: false,
  });
  const existing = mineQuery.data?.results[0];

  const save = useApiMutation((data) => cashCountsApi.save(data), {
    invalidates: [qk.finance.cashCounts().slice(0, 2), ['activity-logs']],
  });

  function clearNotice() {
    setMessage('');
    setError('');
  }

  async function handleSave(notes) {
    clearNotice();
    try {
      const { data } = await save.mutateAsync({ branch: Number(branchId), date: backDate, ...notes });
      setMessage(`Saved ${formatLKR(data.total)} for ${formatDate(data.date)}.`);
    } catch (err) {
      const dateError = err?.response?.data?.date;
      setError(dateError ? [].concat(dateError).join(' ') : apiErrorMessage(err));
    }
  }

  const loadError = branchesQuery.error || mineQuery.error;

  return (
    <div className="space-y-6">
      <PageHeader
        title="Cash Count"
        description="At the end of the day, enter how many of each note you have and what you deposited."
      />

      <section className="card space-y-4 p-5">
        <div className="grid max-w-lg gap-4 sm:grid-cols-2">
          <FormField label="Branch">
            <select
              className="input"
              aria-label="Branch"
              value={branchId}
              onChange={(event) => {
                setChosenBranch(event.target.value);
                clearNotice();
              }}
            >
              {active.map((row) => (
                <option key={row.id} value={row.id}>
                  {row.name}
                </option>
              ))}
            </select>
          </FormField>
          {canBackdate ? (
            <EntryDateField
              label="Date"
              value={date}
              onChange={(value) => {
                setDate(value);
                clearNotice();
              }}
            />
          ) : (
            <div>
              <span className="label">Date</span>
              <p className="py-2 text-sm font-semibold text-slate-900">{formatDate(today)}</p>
            </div>
          )}
        </div>

        {loadError ? (
          <p className="text-sm font-medium text-rose-600" role="alert">
            {apiErrorMessage(loadError)}
          </p>
        ) : branchesQuery.isSuccess && !branchId ? (
          <p className="text-sm text-slate-500">There is no active branch to count for.</p>
        ) : mineQuery.isPending ? (
          <p className="text-sm text-slate-500">Loading...</p>
        ) : (
          <NotesForm
            key={`${branchId}-${day}-${existing?.updated_at || 'new'}`}
            existing={existing}
            saving={save.isPending}
            onSave={handleSave}
          />
        )}

        {message ? (
          <p className="text-sm font-medium text-emerald-700" role="status">{message}</p>
        ) : null}
        {error ? (
          <p className="text-sm font-medium text-rose-600" role="alert">{error}</p>
        ) : null}
      </section>

      {branchId ? <DepositForm branchId={branchId} day={day} backDate={backDate} /> : null}

      <SavedCounts
        today={today}
        seesAll={canAccess(ADMIN_MANAGER, user.role)}
        branches={branches}
      />
    </div>
  );
}
