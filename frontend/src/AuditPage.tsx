import { useEffect, useState } from 'react';
import { request } from './data';
import { useAccess } from './auth';
import { RefreshCw } from 'lucide-react';

type AuditEvent = { id: number; at: string; event: string; username: string; address: string; method: string; path: string; status: number | null; detail: Record<string, unknown> };
const labels: Record<string, string> = {
  login: 'Вход', logout: 'Выход', login_rejected: 'Вход отклонён', login_limited: 'Ограничение попыток входа',
  password_setup_required: 'Требуется смена временного пароля', password_setup_rejected: 'Смена пароля отклонена', password_changed: 'Пароль изменён пользователем',
  email_changed: 'Изменена почта входа', email_code_sent: 'Письмо с кодом отправлено', email_delivery_failed: 'Ошибка отправки письма', email_send_limited: 'Ограничение отправки писем',
  mfa_challenge: 'Запрошен второй фактор', mfa_enrolled: 'Подключён Authenticator', mfa_rejected: 'Код отклонён', mfa_limited: 'Ограничение попыток второго фактора', mfa_reset: 'Сброс Authenticator', recovery_code_used: 'Использован резервный код',
  account_created: 'Создан аккаунт', account_changed: 'Изменён аккаунт', account_disabled: 'Аккаунт отключён', role_changed: 'Изменена роль', sessions_revoked: 'Сессии отозваны', audit_access_changed: 'Изменён доступ к аудиту',
  page_view: 'Открыта страница', data_read: 'Получены данные', request_failed: 'Ошибка запроса', access_denied: 'Доступ запрещён', export: 'Выгрузка', export_failed: 'Ошибка выгрузки', operation: 'Операция', operation_failed: 'Ошибка операции', audit_view: 'Просмотр аудита',
};
function details(row: AuditEvent) {
  const detail = row.detail, parts: string[] = [];
  if (detail.actor === 'local-admin') parts.push('Администратор сервера');
  if (detail.actor === 'account-owner') parts.push('Владелец аккаунта');
  if (detail.first_login === true) parts.push('Первый вход');
  if (detail.role) parts.push(`Роль: ${detail.role === 'analyst' ? 'Аналитик' : 'Зритель'}`);
  if (detail.factor) parts.push(detail.factor === 'email' ? 'Код из письма' : detail.factor === 'recovery' ? 'Резервный код' : detail.factor === 'totp' ? 'Google Authenticator' : 'Пароль');
  if (typeof detail.granted === 'boolean') parts.push(detail.granted ? 'Право выдано' : 'Право отозвано');
  if (detail.enrollment === true) parts.push('Первое подключение');
  if (detail.reason) parts.push(detail.reason === 'invalid_challenge' ? 'Вход истёк или отменён' : detail.reason === 'password_policy' ? 'Не выполнены требования к новому паролю' : 'Неверный или использованный код');
  return parts.join(' · ') || '—';
}
export default function AuditPage() {
  const { user } = useAccess(), [rows, setRows] = useState<AuditEvent[]>([]), [before, setBefore] = useState<number | null>(null);
  const [username, setUsername] = useState(''), [filter, setFilter] = useState(''), [page, setPage] = useState<number | null>(null), [attempt, retry] = useState(0);
  const [loading, setLoading] = useState(true), [error, setError] = useState(''), [days, setDays] = useState(365);
  useEffect(() => {
    if (!user?.canAudit) return;
    const controller = new AbortController(), params = new URLSearchParams({ limit: '100' });
    if (page) params.set('before', String(page)); if (filter) params.set('username', filter);
    setLoading(true); setError(''); setRows([]); setBefore(null);
    request(`/api/v1/audit/events?${params}`, controller.signal).then(response => response.json()).then(data => {
      if (!Array.isArray(data.events) || !data.events.every((row: AuditEvent) => typeof row.id === 'number' && typeof row.at === 'string' && typeof row.event === 'string')) throw new Error('Не удалось прочитать журнал.');
      if (!controller.signal.aborted) { setRows(data.events); setBefore(data.nextBefore); setDays(data.retentionDays); setLoading(false); }
    }).catch(reason => { if (!controller.signal.aborted) { setError(String(reason)); setLoading(false); } });
    return () => controller.abort();
  }, [user?.canAudit, filter, page, attempt]);
  if (!user?.canAudit) return <main><p role="alert">Для просмотра журнала требуется отдельное право администратора аудита.</p></main>;
  return <main><div className="page-heading"><div><div className="eyebrow">СЕРВИС</div><h1>Журнал аудита</h1><p className="muted">Хранение: {days} дней. Время показано в часовом поясе браузера.</p></div><button type="button" disabled={loading} onClick={() => { setPage(null); retry(value => value + 1); }}><RefreshCw size={16} />Обновить</button></div>
    <section className="section"><form className="audit-filter" onSubmit={event => { event.preventDefault(); setPage(null); setFilter(username.trim().toLowerCase()); }}><label htmlFor="audit-username">Пользователь</label><input id="audit-username" maxLength={254} value={username} placeholder="Все пользователи" onChange={event => setUsername(event.target.value)} /><button type="submit" disabled={loading}>Показать</button></form>
      {loading ? <p role="status">Загрузка журнала…</p> : error ? <p role="alert">{error}</p> : <div className="table-wrap"><table><thead><tr><th>Время</th><th>Пользователь</th><th>Действие</th><th>Ресурс</th><th>Результат</th><th>IP-адрес</th><th>Сведения</th></tr></thead><tbody>{rows.map(row => <tr key={row.id}><td>{new Date(row.at).toLocaleString('ru-RU')}</td><td>{row.username || '—'}</td><td>{labels[row.event] ?? row.event}</td><td>{row.method} {row.path || '—'}</td><td>{row.status ?? '—'}</td><td>{row.address || '—'}</td><td>{details(row)}</td></tr>)}</tbody></table>{!rows.length && <p>Нет событий по выбранному фильтру.</p>}</div>}
      <div className="audit-pagination"><button type="button" disabled={loading || page === null} onClick={() => setPage(null)}>Последние события</button><button type="button" disabled={loading || before === null} onClick={() => setPage(before)}>Более ранние</button></div>
    </section></main>;
}
