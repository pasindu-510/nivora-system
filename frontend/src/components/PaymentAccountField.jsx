import { useQuery } from '@tanstack/react-query';
import { cashAccountsApi } from '../api/endpoints.js';
import { qk } from '../api/queryKeys.js';
import FormField from './FormField.jsx';

const PARAMS = { page_size: 100 };

/**
 * Which account a collected payment goes into.
 *
 * CASH goes into a cash account (preselected when there is only one, optional
 * only when the shop has none). TRANSFER needs any account. CARD has none.
 */
export function resolvePaymentAccount(accounts, method, chosen) {
  const active = accounts.filter((row) => row.is_active !== false);
  let options = [];
  if (method === 'CASH') options = active.filter((row) => row.type === 'CASH');
  else if (method === 'TRANSFER') options = active;
  const picked = options.find((row) => String(row.id) === String(chosen));
  const only = method === 'CASH' && options.length === 1 ? options[0] : null;
  return {
    options,
    value: picked || only ? String((picked || only).id) : '',
    required: method === 'TRANSFER' || options.length > 0,
  };
}

/** `chosen` is the form value; send `value`, and block saving on `error`. */
export function usePaymentAccount(method, chosen, { enabled = true } = {}) {
  const query = useQuery({
    queryKey: qk.finance.cashAccounts(PARAMS),
    queryFn: async () => (await cashAccountsApi.list(PARAMS)).data,
    enabled,
  });
  const resolved = resolvePaymentAccount(query.data?.results || [], method, chosen);
  let error = '';
  if (method !== 'CARD') {
    // Never save cash without an account just because the list is missing.
    if (query.isPending) error = 'Accounts are still loading. Try again in a moment.';
    else if (!query.data) error = 'Could not load the accounts. Refresh the page and try again.';
    else if (resolved.required && !resolved.value) {
      error =
        method === 'CASH'
          ? 'Select the cash account the money went into.'
          : 'Select a cash account for bank transfers.';
    }
  }
  return { ...resolved, error, visible: method !== 'CARD' && (resolved.required || Boolean(error)) };
}

export default function PaymentAccountField({ account, onChange, error }) {
  if (!account.visible) return null;
  return (
    <FormField label="Cash account" required error={error}>
      <select
        className="input"
        name="cash_account"
        aria-label="Cash account"
        value={account.value}
        onChange={onChange}
      >
        <option value="">Select cash account</option>
        {account.options.map((row) => (
          <option key={row.id} value={row.id}>
            {row.name} ({row.type})
          </option>
        ))}
      </select>
    </FormField>
  );
}
