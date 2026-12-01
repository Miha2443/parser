import { useEffect, useRef, useState } from 'react';
import { FileSpreadsheet, RefreshCw } from 'lucide-react';
import { useAccess } from './auth';
import { download } from './format';
import { stockExportUrl } from './moscowPropertyData';
import { stockExportBlob } from './moscowStockDownload';

export default function MoscowStockExport({ apiQuery, kind, version, sourceDate, text = false, disabled = false }: {
  apiQuery: string; kind: 'map' | 'categories'; version: string; sourceDate: string; text?: boolean; disabled?: boolean;
}) {
  const { canAnalyze, user } = useAccess(), allowed = useRef(canAnalyze), active = useRef<AbortController>();
  allowed.current = canAnalyze;
  const [busy, setBusy] = useState(false), [error, setError] = useState('');
  const url = stockExportUrl(apiQuery, kind, version);
  useEffect(() => { active.current?.abort(); setBusy(false); setError(''); return () => active.current?.abort(); }, [url, canAnalyze, user?.username]);
  async function save() {
    if (!allowed.current || disabled || busy) return;
    const controller = new AbortController(); active.current?.abort(); active.current = controller;
    setBusy(true); setError('');
    try {
      const blob = await stockExportBlob(apiQuery, kind, version, controller.signal);
      if (controller.signal.aborted || !allowed.current) return;
      const link = URL.createObjectURL(blob);
      try { download(link, `moscow-stock-${kind}-${sourceDate}.xlsx`); }
      finally { window.setTimeout(() => URL.revokeObjectURL(link), 1000); }
    } catch (reason) {
      if (!controller.signal.aborted && allowed.current) setError(reason instanceof Error ? reason.message : 'Не удалось сформировать Excel. Повторите скачивание.');
    } finally {
      if (active.current === controller && !controller.signal.aborted) { active.current = undefined; setBusy(false); }
    }
  }
  if (!canAnalyze) return null;
  const label = kind === 'map' ? 'Скачать итоги районов и объекты в Excel' : 'Скачать площади по назначению и объекты в Excel';
  return <span className="excel-export-control stock-export-control"><button type="button" className={text ? undefined : 'icon-button'} title={label} aria-label={label} disabled={disabled || busy} onClick={() => void save()}>
    {busy ? <RefreshCw size={16} className="loading-icon" /> : <FileSpreadsheet size={16} />}{text && (busy ? 'Формирование…' : 'Excel')}
  </button>{busy && <span className="muted" role="status">Формируется Excel с объектами. Для всего города это может занять несколько минут.</span>}{error && <span className="warning-text" role="alert">{error}</span>}</span>;
}
