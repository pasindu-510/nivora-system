import { useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import { attendanceApi, usersApi } from '../api/endpoints.js';
import { qk } from '../api/queryKeys.js';
import { apiErrorMessage, getShopDevice, setShopDevice } from '../api/client.js';
import { formatDate, toDateInputValue } from '../utils/format.js';
import { roleLabel } from '../utils/permissions.js';
import useDocumentTitle from '../hooks/useDocumentTitle.js';
import { useApiMutation } from '../hooks/useApiMutation.js';
import PageHeader from '../components/PageHeader.jsx';
import DataTable from '../components/DataTable.jsx';
import Modal from '../components/Modal.jsx';

const LOOKUP = { page_size: 100 };

const time = (value) =>
  value
    ? new Date(value).toLocaleTimeString('en-GB', { hour: '2-digit', minute: '2-digit' })
    : '—';

const duration = (minutes) =>
  minutes === null ? '—' : `${Math.floor(minutes / 60)}h ${String(minutes % 60).padStart(2, '0')}m`;

const columns = [
  { key: 'date', header: 'Date', render: (row) => formatDate(row.date) },
  {
    key: 'employee',
    header: 'Employee',
    render: (row) => (
      <div>
        <span className="block font-semibold text-slate-900">{row.full_name || row.username}</span>
        <span className="block text-xs text-slate-500">{roleLabel(row.role)}</span>
      </div>
    ),
  },
  {
    key: 'start',
    header: 'Start',
    render: (row) =>
      row.start ? (
        time(row.start)
      ) : (
        <span className="badge bg-slate-100 text-slate-600">No record</span>
      ),
  },
  { key: 'end', header: 'End', render: (row) => time(row.end) },
  { key: 'minutes', header: 'Hours', align: 'right', render: (row) => duration(row.minutes) },
  { key: 'device', header: 'Computer', render: (row) => row.device || '—' },
];

/** Register this browser as a shop computer, and remove registered ones. */
function ShopComputers() {
  const [name, setName] = useState('');
  const [mine, setMine] = useState(getShopDevice);
  const [removing, setRemoving] = useState(null);
  const [error, setError] = useState('');

  const query = useQuery({
    queryKey: ['shop-devices'],
    queryFn: async () => (await attendanceApi.devices()).data,
  });
  const devices = query.data || [];
  const registered = devices.find((device) => device.id === mine?.id);

  const register = useApiMutation((data) => attendanceApi.register(data), {
    invalidates: [['shop-devices'], ['activity-logs']],
  });
  const remove = useApiMutation((id) => attendanceApi.removeDevice(id), {
    invalidates: [['shop-devices'], ['activity-logs']],
  });

  async function handleRegister(event) {
    event.preventDefault();
    setError('');
    if (!name.trim()) {
      setError('Enter a name for this computer.');
      return;
    }
    try {
      const { data } = await register.mutateAsync({ name: name.trim() });
      const device = { id: data.id, token: data.token };
      setShopDevice(device);
      setMine(device);
      setName('');
    } catch (err) {
      setError(apiErrorMessage(err));
    }
  }

  async function handleRemove() {
    setError('');
    try {
      await remove.mutateAsync(removing.id);
      if (removing.id === mine?.id) {
        setShopDevice(null);
        setMine(null);
      }
    } catch (err) {
      setError(apiErrorMessage(err));
    }
    setRemoving(null);
  }

  return (
    <section className="card p-5">
      <h2 className="text-base font-bold text-slate-900">Shop computers</h2>
      <p className="mt-1 text-sm text-slate-500">
        Start and end times are counted only on these. Open this page on each shop computer to
        register it.
      </p>

      {error || query.isError ? (
        <p className="mt-3 text-sm font-medium text-rose-600" role="alert">
          {error || apiErrorMessage(query.error)}
        </p>
      ) : null}

      {devices.length ? (
        <ul className="mt-4 divide-y divide-slate-100">
          {devices.map((device) => (
            <li key={device.id} className="flex items-center justify-between gap-3 py-2.5 text-sm">
              <span className="min-w-0 truncate font-medium text-slate-700">
                {device.name}
                {device.id === mine?.id ? (
                  <span className="badge ml-2 bg-emerald-50 text-emerald-700">This computer</span>
                ) : null}
              </span>
              <button
                type="button"
                className="btn-secondary px-2.5 py-1 text-xs"
                onClick={() => setRemoving(device)}
              >
                Remove
              </button>
            </li>
          ))}
        </ul>
      ) : null}

      {!query.isPending && !registered ? (
        <form onSubmit={handleRegister} noValidate className="mt-4 flex flex-wrap gap-2">
          <input
            className="input w-full sm:max-w-xs"
            aria-label="Name for this computer"
            placeholder="e.g. Front counter"
            maxLength={100}
            value={name}
            onChange={(event) => setName(event.target.value)}
          />
          <button type="submit" className="btn-primary" disabled={register.isPending}>
            {register.isPending ? 'Registering...' : 'Register this computer'}
          </button>
        </form>
      ) : null}

      <Modal
        open={Boolean(removing)}
        onClose={() => setRemoving(null)}
        title="Remove shop computer?"
        description={`Use on "${removing?.name}" will no longer count.`}
        size="sm"
        footer={
          <>
            <button type="button" className="btn-secondary" onClick={() => setRemoving(null)}>
              Cancel
            </button>
            <button
              type="button"
              className="btn-danger"
              onClick={handleRemove}
              disabled={remove.isPending}
            >
              Remove
            </button>
          </>
        }
      />
    </section>
  );
}

export default function AttendancePage() {
  useDocumentTitle('Attendance');
  const today = toDateInputValue(new Date());

  const [from, setFrom] = useState(today);
  const [to, setTo] = useState(today);
  const [user, setUser] = useState('');

  const usersQuery = useQuery({
    queryKey: qk.users.list(LOOKUP),
    queryFn: async () => (await usersApi.list(LOOKUP)).data,
    staleTime: 5 * 60 * 1000,
  });
  const users = usersQuery.data?.results || [];

  const params = { from: from || today, to: to || today, user: user || undefined };
  const query = useQuery({
    queryKey: ['attendance', params],
    queryFn: async () => (await attendanceApi.list(params)).data,
    staleTime: 0,
    refetchInterval: 60 * 1000,
  });

  const dateError = query.error?.response?.data?.to;

  return (
    <div className="space-y-6">
      <PageHeader
        title="Attendance"
        description="Each employee's first and last use of the system on a shop computer."
      />

      <div className="flex flex-col gap-2 sm:flex-row sm:flex-wrap sm:items-center">
        {[
          ['From', from, setFrom],
          ['To', to, setTo],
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
          aria-label="Employee"
          value={user}
          onChange={(event) => setUser(event.target.value)}
        >
          <option value="">All employees</option>
          {users.map((row) => (
            <option key={row.id} value={row.id}>
              {row.full_name || row.username}
            </option>
          ))}
        </select>
      </div>

      {query.isError ? (
        <div
          className="rounded-control border border-amber-200 bg-amber-50 px-4 py-3 text-sm font-medium text-amber-800"
          role="alert"
        >
          {dateError ? [].concat(dateError).join(' ') : apiErrorMessage(query.error)}
        </div>
      ) : null}

      <DataTable
        columns={columns}
        rows={query.data || []}
        rowKey={(row) => `${row.user_id}-${row.date}`}
        loading={query.isPending}
        caption="Start and end time per employee per day"
        emptyTitle="No records"
        emptyDescription="Nobody used a shop computer in these dates."
      />

      <ShopComputers />
    </div>
  );
}
