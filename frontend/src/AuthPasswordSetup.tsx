import { useState, type FormEvent } from 'react';
import { AlertCircle, Eye, EyeOff, RefreshCw } from 'lucide-react';

export type PasswordSetupChallenge = { csrfToken: string; expiresIn: number };
export function readPasswordSetupChallenge(value: unknown): PasswordSetupChallenge | null {
  const row = value as Record<string, unknown> | null;
  if (!row || row.passwordChangeRequired !== true) return null;
  if (typeof row.csrfToken !== 'string' || row.csrfToken.length < 20 || row.csrfToken.length > 256 || !Number.isInteger(row.expiresIn) || Number(row.expiresIn) < 1 || Number(row.expiresIn) > 600) throw new Error('Некорректный ответ сервера смены пароля.');
  return { csrfToken: row.csrfToken, expiresIn: Number(row.expiresIn) };
}

export function personalPasswordError(password: string, confirmation: string) {
  if ([...password].length < 10 || new TextEncoder().encode(password).length > 1024 || !/\p{Lu}/u.test(password) || !/\p{Ll}/u.test(password) || !/\p{Nd}/u.test(password) || /[\u0000-\u001f\u007f]/u.test(password)) return 'Минимум 10 символов, заглавная и строчная буквы и цифра. Можно добавить специальные символы.';
  return password === confirmation ? '' : 'Пароли не совпадают.';
}

export function AuthPasswordSetup({ busy, error, emailLogin, save, cancel }: { busy: boolean; error: string; emailLogin?: boolean; save: (password: string, confirmation: string) => Promise<boolean>; cancel: () => void }) {
  const [password, setPassword] = useState(''), [confirmation, setConfirmation] = useState(''), [visible, setVisible] = useState(false), [validation, setValidation] = useState('');
  async function submit(event: FormEvent) {
    event.preventDefault();
    if (busy) return;
    const problem = personalPasswordError(password, confirmation);
    setValidation(problem);
    if (!problem && await save(password, confirmation)) { setPassword(''); setConfirmation(''); }
  }
  const message = validation || error;
  return <form className="auth-mfa" aria-labelledby="password-setup-title" aria-busy={busy} onSubmit={event => { void submit(event); }}>
    <h1 id="password-setup-title">Создайте свой пароль</h1>
    <p>Вы вошли с временным паролем. Замените его на личный пароль дашборда.</p>
    <p id="password-requirements">Минимум 10 символов, заглавная и строчная буквы и цифра. Специальные символы — по желанию. Новый пароль должен отличаться от временного.</p>
    <label htmlFor="auth-new-password">Новый пароль</label><div className="auth-password"><input id="auth-new-password" type={visible ? 'text' : 'password'} autoComplete="new-password" minLength={10} maxLength={1024} required autoFocus disabled={busy} aria-describedby="password-requirements" value={password} onChange={event => { setPassword(event.target.value); setValidation(''); }} /><button type="button" className="icon-button" disabled={busy} aria-label={visible ? 'Скрыть пароли' : 'Показать пароли'} aria-pressed={visible} onClick={() => setVisible(value => !value)}>{visible ? <EyeOff size={18} /> : <Eye size={18} />}</button></div>
    <label htmlFor="auth-confirm-password">Повторите новый пароль</label><input id="auth-confirm-password" type={visible ? 'text' : 'password'} autoComplete="new-password" minLength={10} maxLength={1024} required disabled={busy} value={confirmation} onChange={event => { setConfirmation(event.target.value); setValidation(''); }} />
    {message && <p className="auth-error" role="alert"><AlertCircle size={17} />{message}</p>}
    <p>{emailLogin ? 'После сохранения отправим код подтверждения на вашу почту.' : 'После сохранения подтвердите вход.'}</p>
    <button className="auth-submit" type="submit" disabled={busy || !password || !confirmation}>{busy && <RefreshCw size={18} className="loading-icon" />}{busy ? 'Сохранение…' : 'Сохранить и продолжить'}</button>
    <button className="auth-retry" type="button" disabled={busy} onClick={cancel}>Вернуться к входу</button>
  </form>;
}
