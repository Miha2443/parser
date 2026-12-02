import { useState, type FormEvent } from 'react';
import { AlertCircle, RefreshCw, ShieldCheck } from 'lucide-react';

export type MfaChallenge = { csrfToken: string; enrollment: { secret: string; qrDataUrl: string } | null };
export function readMfaChallenge(value: unknown): MfaChallenge | null {
  const row = value as { mfaRequired?: unknown; csrfToken?: unknown; enrollment?: unknown } | null;
  if (!row || row.mfaRequired !== true) return null;
  const enrollment = row.enrollment as { secret?: unknown; qrDataUrl?: unknown } | null;
  if (typeof row.csrfToken !== 'string' || row.csrfToken.length < 20 || !(enrollment === null || enrollment && typeof enrollment.secret === 'string' && /^[A-Z2-7]{32}$/.test(enrollment.secret) && typeof enrollment.qrDataUrl === 'string' && enrollment.qrDataUrl.length < 100000 && /^data:image\/svg\+xml;base64,[A-Za-z0-9+/=]+$/.test(enrollment.qrDataUrl))) throw new Error('Некорректный ответ сервера второго фактора.');
  return { csrfToken: row.csrfToken, enrollment: enrollment as MfaChallenge['enrollment'] };
}

export function AuthMfaForm({ challenge, busy, error, verify, cancel }: { challenge: MfaChallenge; busy: boolean; error: string; verify: (code: string) => Promise<void>; cancel: () => void }) {
  const [code, setCode] = useState(''), [recovery, setRecovery] = useState(false);
  async function submit(event: FormEvent) { event.preventDefault(); if (!busy && code.trim()) { await verify(code.trim()); setCode(''); } }
  return <form className="auth-mfa" aria-labelledby="auth-mfa-title" aria-busy={busy} onSubmit={event => { void submit(event); }}>
    <h1 id="auth-mfa-title">{challenge.enrollment ? 'Подключение Google Authenticator' : 'Подтверждение входа'}</h1>
    {challenge.enrollment ? <><p>Откройте Google Authenticator, нажмите «+» и отсканируйте QR-код.</p><img className="auth-mfa-qr" src={challenge.enrollment.qrDataUrl} alt="QR-код подключения Google Authenticator" width="190" height="190" /><details><summary>Ввести ключ вручную</summary><code className="auth-mfa-secret">{challenge.enrollment.secret}</code><p>Ключ для временных кодов (TOTP). Никому его не сообщайте.</p></details></> : <p>{recovery ? 'Введите один из сохранённых резервных кодов. Каждый код можно использовать один раз.' : 'Введите шестизначный код из Google Authenticator.'}</p>}
    <label htmlFor="auth-mfa-code">{recovery ? 'Резервный код' : 'Код из приложения'}</label><input id="auth-mfa-code" type="text" inputMode={recovery ? 'text' : 'numeric'} autoComplete="one-time-code" autoFocus autoCapitalize="none" spellCheck={false} maxLength={recovery ? 39 : 6} disabled={busy} required value={code} onChange={event => setCode(event.target.value)} aria-invalid={!!error} aria-describedby={error ? 'auth-mfa-error' : undefined} />
    {error && <p id="auth-mfa-error" className="auth-error" role="alert"><AlertCircle size={17} />{error}</p>}
    <button className="auth-submit" type="submit" disabled={busy || !code.trim()}>{busy ? <RefreshCw className="loading-icon" size={18} /> : <ShieldCheck size={18} />}{busy ? 'Проверка…' : 'Подтвердить'}</button>
    {!challenge.enrollment && <button className="auth-retry" type="button" disabled={busy} onClick={() => { setRecovery(value => !value); setCode(''); }}>{recovery ? 'Использовать Google Authenticator' : 'Использовать резервный код'}</button>}
    <button className="auth-retry" type="button" disabled={busy} onClick={cancel}>Вернуться к входу</button>
  </form>;
}

export function AuthRecoveryCodes({ codes, done }: { codes: string[]; done: () => void }) {
  return <div className="auth-mfa"><h1>Сохраните резервные коды</h1><p>Они понадобятся при потере телефона. Каждый код действует один раз и используется вместе с паролем. Сохраните их в надёжном месте — повторно этот список не показывается.</p><ol className="auth-recovery-codes">{codes.map(code => <li key={code}><code>{code}</code></li>)}</ol><button className="auth-submit" type="button" onClick={done}><ShieldCheck size={18} />Я сохранил коды</button></div>;
}
