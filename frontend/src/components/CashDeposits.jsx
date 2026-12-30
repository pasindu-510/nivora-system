import { useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import { cashAccountsApi, cashDepositsApi } from '../api/endpoints.js';
import { qk } from '../api/queryKeys.js';
import { apiErrorMessage } from '../api/client.js';
import { useApiMutation } from '../hooks/useApiMutation.js';
import { formatDate, formatLKR } from '../utils/format.js';
import DataTable from './DataTable.jsx';
import FormField from './FormField.jsx';
import Modal from './Modal.jsx';

const ACCOUNT_PARAMS = { page_size: 100, is_active: true };
// Deposits change account balances, which also appear in the reports.
const INVALIDATES = [['finance'], qk.reports.root, ['activity-logs']];

function fieldErrors(err) {
  const data = err?.response?.data;
  if (!data || typeof data !== 'object') return {};
  return Object.fromEntries(
    Object.entries(data).map(([name, value]) => [name, [].concat(value).join(' ')]),
  );
}

/** Record cash taken to the bank for the branch and day chosen on the page. */
export function DepositForm({ branchId, day, backDate }) {
  const [amount, setAmount] = useState('');
  const [fromChoice, setFrom] = useState('');
  const [toChoice, setTo] = useState('');
  const [note, setNote] = useState('');
  const [errors, setErrors] = useState({});
  const [message, setMessage] = useState('');

  const accountsQuery = useQuery({
    queryKey: qk.finance.cashAccounts(ACCOUNT_PARAMS),
    queryFn: async () => (await cashAccountsApi.list(ACCOUNT_PARAMS)).data,
  });
  const accounts = accountsQuery.data?.results || [];
  const cash = accounts.filter((row) => row.type === 'CASH');
  const bank = accounts.filter((row) => row.type === 'BANK');
  // Only preselect when there is nothing to choose between.
  const from = fromChoice || (cash.length === 1 ? String(cash[0].id) : '');
  const to = toChoice || (bank.length === 1 ? String(bank[0].id) : '');

  const save = useApiMutation((data) => cashDepositsApi.create(data), {
    invalidates: INVALIDATES,
  });

  async function handleSubmit(event) {
    event.preventDefault();
    setMessage('');
    const found = {};
    if (!(Number(amount) > 0)) found.amount = 'Enter the amount deposited.';
    if (!from) found.from_account = 'Choose the cash account.';
    if (!to) found.to_account = 'Choose the bank account.';
    setErrors(found);
    if (Object.keys(found).length) return;
    try {
      const { data } = await save.mutateAsync({
        branch: Number(branchId),
        date: backDate,
        amount,
        from_account: Number(from),
        to_account: Number(to),
        note: note.trim(),
      });
      setMessage(
        `Deposited ${formatLKR(data.amount)} to ${data.to_account_name} for ${formatDate(data.date)}.`,
      );
      setAmount('');
      setNote('');
    } catch (err) {
      const fields = fieldErrors(err);
      const known = ['amount', 'from_account', 'to_account', 'note'].some((name) => fields[name]);
      setErrors({ ...fields, form: known ? '' : fields.date || apiErrorMessage(err) });
    }
  }

  let body;
  if (accountsQuery.isPending) {
    body = <p className="text-sm text-slate-500">Loading...</p>;
  } else if (accountsQuery.isError) {
    body = (
      <p className="text-sm font-medium text-rose-600" role="alert">
        {apiErrorMessage(accountsQuery.error)}
      </p>
    );
  } else if (!cash.length || !bank.length) {
    body = (
      <p className="text-sm text-slate-600">
        A deposit needs an active {!cash.length ? 'cash' : 'bank'} account. The business admin can
        add one in Finance Settings.
      </p>
    );
  } else {
    body = (
      <form onSubmit={handleSubmit} noValidate className="max-w-lg space-y-4">
        <div className="grid gap-4 sm:grid-cols-2">
          <FormField label="Amount deposited" required error={errors.amount}>
            <input
              className="input"
              type="number"
              inputMode="decimal"
              min="0.01"
              step="0.01"
              aria-label="Amount deposited"
              value={amount}
              onChange={(event) => setAmount(event.target.value)}
            />
          </FormField>
          <FormField label="Note" error={errors.note}>
            <input
              className="input"
              type="text"
              maxLength={200}
              aria-label="Deposit note"
              placeholder="Slip number"
              value={note}
              onChange={(event) => setNote(event.target.value)}
            />
          </FormField>
          {[
            ['From cash account', from, setFrom, cash, errors.from_account],
            ['To bank account', to, setTo, bank, errors.to_account],
          ].map(([label, value, set, options, error]) => (
            <FormField key={label} label={label} required error={error}>
              <select
                className="input"
                aria-label={label}
                value={value}
                onChange={(event) => set(event.target.value)}
              >
                <option value="">Choose...</option>
                {options.map((row) => (
                  <option key={row.id} value={row.id}>
                    {row.name}
                  </option>
                ))}
              </select>
            </FormField>
          ))}
        </div>
        <button type="submit" className="btn-primary" disabled={save.isPending}>
          {save.isPending ? 'Saving...' : 'Save deposit'}
        </button>
      </form>
    );
  }

  return (
    <section className="card space-y-4 p-5">
      <div>
        <h2 className="text-base font-bold text-slate-900">Bank deposit</h2>
        <p className="text-sm text-slate-500">
          Cash you took to the bank on {formatDate(day)}. Saving moves the amount from the cash
          account to the bank account.
        </p>
      </div>
      {body}
      {message ? (
        <p className="text-sm font-medium text-emerald-700" role="status">{message}</p>
      ) : null}
      {errors.form ? (
        <p className="text-sm font-medium text-rose-600" role="alert">{errors.form}</p>
      ) : null}
    </section>
  );
}

/** Deposits in the page's date range; managers and admins can remove one. */
export function SavedDeposits({ params, canRemove }) {
  const [target, setTarget] = useState(null);
  const [error, setError] = useState('');
  const query = useQuery({
    queryKey: qk.finance.cashDeposits(params),
    queryFn: async () => (await cashDepositsApi.list(params)).data,
    staleTime: 0,
  });
  const remove = useApiMutation((id) => cashDepositsApi.remove(id), { invalidates: INVALIDATES });

  function close() {
    setTarget(null);
    setError('');
  }

  async function handleRemove() {
    setError('');
    try {
      await remove.mutateAsync(target.id);
      close();
    } catch (err) {
      setError(apiErrorMessage(err));
    }
  }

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
    { key: 'from_account_name', header: 'From' },
    { key: 'to_account_name', header: 'To' },
    { key: 'note', header: 'Note', render: (row) => row.note || '—' },
    {
      key: 'amount',
      header: 'Amount',
      align: 'right',
      render: (row) => (
        <span className="whitespace-nowrap font-semibold text-slate-900">
          {formatLKR(row.amount)}
        </span>
      ),
    },
  ];
  if (canRemove) {
    columns.push({
      key: 'actions',
      header: '',
      align: 'right',
      render: (row) => (
        <button type="button" className="btn-secondary" onClick={() => setTarget(row)}>
          Remove
        </button>
      ),
    });
  }

  if (query.isError) {
    return (
      <p className="card p-5 text-sm font-medium text-rose-600" role="alert">
        {[].concat(query.error?.response?.data?.to || apiErrorMessage(query.error)).join(' ')}
      </p>
    );
  }

  return (
    <>
      <DataTable
        columns={columns}
        rows={query.data?.results || []}
        loading={query.isPending}
        caption="Cash deposited to the bank"
        emptyTitle="No deposits"
        emptyDescription="Nothing was deposited in these dates."
      />
      {query.data?.results.length ? (
        <p className="text-right text-sm font-bold text-slate-900">
          Total deposited: {formatLKR(query.data.total)}
        </p>
      ) : null}
      <Modal
        open={Boolean(target)}
        onClose={close}
        title="Remove deposit?"
        description={
          target
            ? `${formatLKR(target.amount)} goes back from ${target.to_account_name} to ${target.from_account_name}.`
            : ''
        }
        size="sm"
        footer={
          <>
            <button type="button" className="btn-secondary" onClick={close}>
              Cancel
            </button>
            <button
              type="button"
              className="btn-danger"
              onClick={handleRemove}
              disabled={remove.isPending}
            >
              {remove.isPending ? 'Removing...' : 'Remove'}
            </button>
          </>
        }
      >
        {error ? (
          <p className="text-sm font-medium text-rose-600" role="alert">{error}</p>
        ) : null}
      </Modal>
    </>
  );
}
