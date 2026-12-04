import { useState, type ReactNode } from 'react';
import { Building2, ChevronDown, ChevronLeft, House, Landmark, PanelLeftClose, Settings2, UserRound, X } from 'lucide-react';
import './home-navigation.css';
import { useAccess } from './auth';

export default function Sidebar({ open, onClose, compact, onCompact, path, onNavigate }: { open: boolean; onClose: () => void; compact: boolean; onCompact: () => void; path: string; onNavigate: (href: string) => void }) {
  const { canAnalyze, user } = useAccess();
  const [expanded, setExpanded] = useState<Record<string, boolean>>(() => {
    try { return JSON.parse(localStorage.getItem('dashboard.navigation') || '{"market":true,"profile":true,"construction":true,"commissioning":false}'); } catch { return { market: true, profile: true }; }
  });
  function local(title: string, href: string, icon?: ReactNode) {
    return <a className={`nav-link ${path === href ? 'active' : ''}`} href={href} title={title} aria-label={title} aria-current={path === href ? 'page' : undefined} onClick={e => { if (!e.ctrlKey && !e.metaKey && !e.shiftKey && !e.altKey && e.button === 0) { e.preventDefault(); onClose(); onNavigate(href); } }}>{icon}<span>{title}</span></a>;
  }
  function group(id: string, label: string, icon: ReactNode, children: ReactNode, nested = false) {
    return <div className={nested ? 'nav-subgroup' : 'nav-group'}>
      <button className="nav-heading" aria-label={label} aria-expanded={!!expanded[id]} title={label} onClick={() => { const next = { ...expanded, [id]: !expanded[id] }; setExpanded(next); try { localStorage.setItem('dashboard.navigation', JSON.stringify(next)); } catch { /* Navigation also works without storage. */ } }}>{icon}<span>{label}</span><ChevronDown className={expanded[id] ? 'chevron expanded' : 'chevron'} size={14} /></button>
      {expanded[id] && <div className="nav-children">{children}</div>}
    </div>;
  }
  return <>
    {open && <button className="nav-scrim" onClick={onClose} aria-label="Закрыть навигацию" />}
    <aside className={`sidebar dashboard-navigation ${open ? 'is-open' : ''} ${compact ? 'is-compact' : ''}`}>
      <div className="navigation-brand"><a className="brand" href="/home" aria-label="Аналитика Москвы · главная" title="Главная" onClick={event => { if (!event.ctrlKey && !event.metaKey && !event.shiftKey && !event.altKey && event.button === 0) { event.preventDefault(); onClose(); onNavigate('/home'); } }}><div className="brand-mark"><img src="/brand-moscow.svg" alt="" /></div><div className="brand-text"><strong>Аналитика Москвы</strong><span>Недвижимость и экономика</span></div></a><button className="icon-button mobile-close" onClick={onClose} title="Закрыть навигацию" aria-label="Закрыть навигацию"><X size={18} /></button></div>
      <div className="nav-caption">РАБОЧЕЕ ПРОСТРАНСТВО</div>
      <nav className="navigation-home" aria-label="Главная">
        {local('Главная', '/home', <House size={19} />)}
      </nav>
      <nav className="navigation-sections" aria-label="Разделы аналитики">
        {group('market', 'Рынок недвижимости', <Building2 size={17} />, <>
          {local('Существующее положение', '/moscow-property')}
          {group('construction', 'Текущее строительство', null, <>{local('Дерево текущего строительства', '/construction/tree')}{local('Разрешения на строительство', '/construction/permits')}{local('Данные ДОМ.РФ', '/construction/domrf')}{local('Квартирография', '/apartments')}{local('Карта объектов', '/map')}</>, true)}
          {group('commissioning', 'Ввод недвижимости', null, <>{local('Оперативные данные', '/commissioning/operational')}{local('Годовой ввод', '/commissioning/annual')}{local('Ввод по неделям', '/commissioning/weekly')}{local('Ввод линейных объектов', '/commissioning/linear')}</>, true)}
          {group('profile', 'Профиль застройщика', null, <>{local('Профиль', '/', <UserRound size={15} />)}{local('Квартирография по застройщику', '/apartments/developer')}</>, true)}
        </>)}
        {group('statistics', 'Мосстат / Росстат', <Landmark size={17} />, <>{local('ВВП и ВРП', '/economics/accounts')}{local('ИПЦ', '/economics/ipc')}{local('Заработная плата', '/economics/salary')}</>)}
        {group('cbr', 'ЦБ РФ', <Landmark size={17} />, <>{local('Ипотечное кредитование', '/economics/mortgage')}{local('Льготное ипотечное кредитование', '/economics/preferential-mortgage')}</>)}
        {group('service', 'Сервис', <Settings2 size={17} />, <>{canAnalyze && local('Калькулятор сопоставимых цен', '/service/constant-prices')}{local('Демонстрация', '/demo')}{canAnalyze && local('Отправка в TDM', '/tdm')}{canAnalyze && local('Журнал обновлений', '/updates')}{user?.canAudit && local('Журнал аудита', '/service/audit')}</>)}
      </nav>
      <div className="sidebar-bottom"><button className="icon-button collapse-nav" onClick={onCompact} title={compact ? 'Развернуть боковую панель' : 'Свернуть боковую панель'}>{compact ? <ChevronLeft className="rotate" size={17} /> : <PanelLeftClose size={17} />}</button></div>
    </aside>
  </>;
}
