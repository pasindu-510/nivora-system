import { useState } from 'react';
import { salesApi } from '../api/endpoints.js';
import { qk } from '../api/queryKeys.js';
import { apiErrorMessage } from '../api/client.js';
import { useAuth } from '../context/AuthContext.jsx';
import { useApiMutation } from '../hooks/useApiMutation.js';
import { ADMIN_MANAGER, canAccess } from '../utils/permissions.js';
import CustomerPicker from './CustomerPicker.jsx';

/**
 * Move a saved sale to another customer (managers and owners). The form is
 * inline because CustomerPicker opens its own modal for a new customer.
 */
export default function ChangeSaleCustomer({ sale }) {
  const { user } = useAuth();
  const [open, setOpen] = useState(false);
  const [customer, setCustomer] = useState(null);
  const [error, setError] = useState('');

  const mutation = useApiMutation((id) => salesApi.changeCustomer(sale.id, { customer: id }), {
    invalidates: [qk.sales.root, qk.customers.root, ['installments'], ['dashboard'], ['activity-logs']],
  });

  if (!canAccess(ADMIN_MANAGER, user?.role) || sale.status === 'CANCELLED') return null;

  function openForm() {
    setCustomer(
      sale.customer
        ? {
            id: sale.customer,
            name: sale.customer_name,
            phone: sale.customer_phone,
            nic: sale.customer_nic,
            is_blacklisted: sale.customer_blacklisted,
            blacklist_reason: sale.customer_blacklist_reason,
          }
        : null,
    );
    setError('');
    setOpen(true);
  }

  async function save() {
    setError('');
    try {
      await mutation.mutateAsync(customer ? customer.id : null);
      setOpen(false);
    } catch (err) {
      const message = err?.response?.data?.customer;
      setError((Array.isArray(message) ? message[0] : message) || apiErrorMessage(err));
    }
  }

  if (!open) {
    return (
      <button
        type="button"
        className="btn-secondary mt-3 px-2.5 py-1 text-xs"
        onClick={openForm}
      >
        {sale.customer ? 'Change customer' : 'Add customer'}
      </button>
    );
  }

  const unchanged = (customer ? customer.id : null) === (sale.customer || null);
  return (
    <div className="mt-3 space-y-3 border-t border-slate-200 pt-3">
      <CustomerPicker
        label="Customer"
        value={customer}
        onChange={setCustomer}
        required={!sale.is_single_payment}
        emptyLabel={sale.is_single_payment ? 'Walk-in customer' : 'Select a customer'}
        excludeIds={(sale.guarantors || []).map((person) => person.id)}
      />
      {error ? (
        <p className="text-sm font-medium text-rose-600" role="alert">
          {error}
        </p>
      ) : null}
      <div className="flex justify-end gap-2">
        <button
          type="button"
          className="btn-secondary px-2.5 py-1 text-xs"
          onClick={() => setOpen(false)}
        >
          Close
        </button>
        <button
          type="button"
          className="btn-primary px-2.5 py-1 text-xs"
          onClick={save}
          disabled={mutation.isPending || unchanged || (!customer && !sale.is_single_payment)}
        >
          {mutation.isPending ? 'Saving...' : 'Save customer'}
        </button>
      </div>
    </div>
  );
}
