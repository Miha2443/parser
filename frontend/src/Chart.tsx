import { useEffect, useRef, useState, type ReactNode } from 'react';
import * as echarts from 'echarts/core';
import { BarChart, PieChart, LineChart } from 'echarts/charts';
import { GridComponent, TooltipComponent, LegendComponent, GraphicComponent, AriaComponent, MarkPointComponent } from 'echarts/components';
import { CanvasRenderer } from 'echarts/renderers';
import { ChevronDown, Download, ImageDown } from 'lucide-react';
import { categories, chartNumberFormatter, download, exportCsv, number, sumAreas } from './format';
import type { AnnualRow, Areas, CategoryKey, Delay, Theme } from './types';
import { createResponsiveChart } from './responsiveChart';
import { AnalystOnly, useAccess } from './auth';
import { ExcelExportButton } from './ExcelExport';

echarts.use([BarChart, PieChart, LineChart, GridComponent, TooltipComponent, LegendComponent, GraphicComponent, AriaComponent, MarkPointComponent, CanvasRenderer]);
type ChartOption = echarts.EChartsCoreOption;
type LegendStyle = { color?: string; borderType?: 'solid' | 'dashed' | 'dotted' };
export type ChartLegendItem = LegendStyle & { name: string };
export function chartLegendItems(option: ChartOption): ChartLegendItem[] {
  const series = option.series as { type: string; name?: string; itemStyle?: LegendStyle; data?: { name: string; itemStyle?: LegendStyle }[] }[];
  return series?.[0]?.type === 'pie' ? series[0].data?.map(d => ({ name: d.name, color: d.itemStyle?.color, borderType: d.itemStyle?.borderType })) ?? [] : series?.map(s => ({ name: s.name ?? '', color: s.itemStyle?.color, borderType: s.itemStyle?.borderType })) ?? [];
}
export function Chart({ option, theme, label, rows, filename, height = 310, legendHints = {}, dataContent, onLegendChange, afterLayout, hiddenSeries, showLegend = true }: { option: ChartOption; theme: Theme; label: string; rows: (string | number | null)[][]; filename: string; height?: number; legendHints?: Record<string, string>; dataContent?: ReactNode; onLegendChange?: (hidden: string[]) => void; afterLayout?: (chart: echarts.ECharts) => void; hiddenSeries?: readonly string[]; showLegend?: boolean }) {
  const { canAnalyze } = useAccess();
  const container = useRef<HTMLDivElement>(null);
  const instance = useRef<echarts.ECharts>();
  const layout = useRef(afterLayout);
  layout.current = afterLayout;
  const [showData, setShowData] = useState(false);
  const [localHidden, setHidden] = useState<string[]>([]);
  const hidden = hiddenSeries ?? localHidden;
  const series = option.series as { type: string; name?: string; itemStyle?: LegendStyle; data?: { name: string; itemStyle?: LegendStyle }[] }[];
  const legendItems = chartLegendItems(option);
  useEffect(() => {
    if (!container.current) return;
    const responsive = createResponsiveChart(container.current, () => { if (instance.current) layout.current?.(instance.current); }, chart => { instance.current = chart; layout.current?.(chart); });
    instance.current = responsive.chart;
    return () => { responsive.dispose(); instance.current = undefined; };
  }, []);
  useEffect(() => {
    instance.current?.setOption({ ...option, legend: { show: false, selected: Object.fromEntries(legendItems.map(item => [item.name, !hidden.includes(item.name)])) }, backgroundColor: theme === 'light' ? '#ffffff' : '#202225', textStyle: { fontFamily: 'Segoe UI, Arial, sans-serif', color: theme === 'light' ? '#454b54' : '#c3c9d1', ...option.textStyle }, aria: { enabled: true }, animationDuration: window.matchMedia('(prefers-reduced-motion: reduce)').matches ? 0 : 350 }, true);
    if (instance.current) layout.current?.(instance.current);
  }, [option, theme, hidden, afterLayout]);
  return <div className="chart-block">
    {showLegend && <div className="legend chart-legend">{legendItems.map((item, index) => <button key={item.name} className={hidden.includes(item.name) ? 'legend-off' : ''} aria-pressed={!hidden.includes(item.name)} title={legendHints[item.name] ?? `${hidden.includes(item.name) ? 'Показать' : 'Скрыть'}: ${item.name}`} onMouseEnter={() => { if (series[0]?.type === 'pie') instance.current?.dispatchAction({ type: 'showTip', seriesIndex: 0, dataIndex: index }); }} onMouseLeave={() => instance.current?.dispatchAction({ type: 'hideTip' })} onFocus={() => { if (series[0]?.type === 'pie') instance.current?.dispatchAction({ type: 'showTip', seriesIndex: 0, dataIndex: index }); }} onBlur={() => instance.current?.dispatchAction({ type: 'hideTip' })} onClick={() => { instance.current?.dispatchAction({ type: 'legendToggleSelect', name: item.name }); const next = hidden.includes(item.name) ? hidden.filter(name => name !== item.name) : [...hidden, item.name]; setHidden(next); onLegendChange?.(next); }}><i style={{ background: item.color, ...(item.borderType === 'dashed' ? { border: `1px dashed ${item.color ?? 'currentColor'}`, backgroundImage: 'repeating-linear-gradient(135deg, transparent, transparent 2px, currentColor 2px, currentColor 3px)' } : {}) }} />{item.name}</button>)}</div>}
    <div ref={container} className="chart-canvas" style={{ height }} role="img" aria-label={label} />
    <AnalystOnly><div className="chart-data"><button className="data-toggle" onClick={() => { if (canAnalyze) setShowData(!showData); }} aria-expanded={showData}><ChevronDown size={13} className={showData ? 'chevron expanded' : 'chevron'} />Данные и скачивание</button></div>
{canAnalyze && showData && <div className="chart-data-panel"><div className="export-actions"><button onClick={() => { if (canAnalyze) exportCsv(rows, `${filename}.csv`); }}><Download size={15} />CSV</button><ExcelExportButton rows={rows} filename={filename} label={`Скачать Excel: ${label}`} text /><button onClick={() => { if (!canAnalyze) return; const chart = instance.current; if (chart) download(chart.getDataURL({ type: 'png', pixelRatio: 2, backgroundColor: theme === 'light' ? '#ffffff' : '#202225' }), `${filename}.png`); }}><ImageDown size={15} />PNG</button></div>{dataContent ?? <div className="table-wrap"><table><thead><tr>{rows[0]?.map((cell, i) => <th key={i}>{cell}</th>)}</tr></thead><tbody>{rows.slice(1).map((row, i) => <tr key={i}>{row.map((cell, j) => <td key={j}>{typeof cell === 'number' ? number(cell, 2) : cell ?? '—'}</td>)}</tr>)}</tbody></table></div>}</div>}</AnalystOnly>
  </div>;
}
const escape = (s: string) => s.replaceAll('&', '&amp;').replaceAll('<', '&lt;').replaceAll('>', '&gt;').replaceAll('"', '&quot;');
const tones = (theme: Theme) => ({ muted: theme === 'light' ? '#737b87' : '#a3aab5', line: theme === 'light' ? '#edf0f3' : '#363a40', text: theme === 'light' ? '#222831' : '#f0f2f5' });
export function annualOption(rows: AnnualRow[], theme: Theme): ChartOption {
  const t = tones(theme);
  const measurements = rows.flatMap(row => categories.map(c => row[c.key] == null ? null : row[c.key]! / 1000));
  const shares = rows.flatMap(row => { const total = sumAreas(row); return total ? categories.map(c => row[c.key] == null ? null : row[c.key]! / 1000 * 1000 / total * 100) : []; });
  const format = chartNumberFormatter([...measurements, ...shares]);
  return {
    grid: { left: 8, right: 12, top: 32, bottom: 8, containLabel: true },
    tooltip: { trigger: 'item', confine: true, formatter: (p: { seriesName: string; name: string; value: number; dataIndex: number }) => { const total = rows[p.dataIndex].complete === false ? null : sumAreas(rows[p.dataIndex]); return `<strong>${escape(p.name)} · ${escape(p.seriesName)}</strong><br/>${format(p.value)} тыс. м²${total && p.value != null ? `<br/>Доля в году: ${format(p.value * 1000 / total * 100)}%` : ''}`; } },
    xAxis: { type: 'category', data: rows.map(r => String(r.year)), axisLine: { show: false }, axisTick: { show: false }, axisLabel: { color: t.muted, fontSize: 11, interval: 'auto', hideOverlap: true } },
    yAxis: { type: 'value', name: 'тыс. м²', nameTextStyle: { color: t.muted, align: 'left', padding: [0, 0, 0, 0] }, axisLabel: { color: t.muted, fontSize: 11, formatter: format }, splitLine: { lineStyle: { color: t.line, type: 'dashed' } } },
    series: categories.map(c => ({ type: 'bar', stack: 'area', name: c.label, barMaxWidth: 52, barCategoryGap: '38%', data: rows.map(r => r[c.key] == null ? null : r[c.key]! / 1000), itemStyle: { color: c.color }, emphasis: { focus: 'series' } })),
  };
}
export function donutOption(values: Areas, theme: Theme, labels: Partial<Record<CategoryKey, string>> = {}): ChartOption {
  const total = sumAreas(values);
  const t = tones(theme);
  const format = chartNumberFormatter([...categories.map(c => values[c.key] == null ? null : values[c.key]! / 1000), total == null ? null : total / 1000]);
  return {
    tooltip: { trigger: 'item', confine: true, formatter: (p: { name: string; value: number; percent: number }) => `<strong>${escape(p.name)}</strong><br/>${format(p.value == null ? null : p.value / 1000)} тыс. м² · ${format(p.percent)}%` },
    graphic: [{ type: 'text', left: 'center', top: '42%', style: { text: format(total == null ? null : total / 1000), fill: t.text, font: '600 23px Segoe UI' } }, { type: 'text', left: 'center', top: '56%', style: { text: 'тыс. м²', fill: t.muted, font: '12px Segoe UI' } }],
    series: [{ name: 'Площадь', type: 'pie', radius: ['66%', '87%'], center: ['50%', '50%'], avoidLabelOverlap: true, label: { show: false }, emphasis: { scaleSize: 5, label: { show: false } }, itemStyle: { borderWidth: 2, borderColor: theme === 'light' ? '#fff' : '#202225' }, data: categories.filter(c => values[c.key] != null).map(c => ({ name: labels[c.key] ?? c.label, value: values[c.key], itemStyle: { color: c.color } })) }],
  };
}
export function delayOption(rows: Delay[], theme: Theme): ChartOption {
  const t = tones(theme);
  const format = chartNumberFormatter(rows.flatMap(row => [row.completed, row.delayed, row.clarification].map(value => value == null ? null : value / 1000)));
  return {
    grid: { left: 8, right: 12, top: 30, bottom: 8, containLabel: true },
    tooltip: { trigger: 'item', confine: true, formatter: (p: { name: string; seriesName: string; value: number }) => `<strong>${escape(p.name)} · ${escape(p.seriesName)}</strong><br/>${format(p.value)} тыс. м²` },
    xAxis: { type: 'category', data: rows.map(r => String(r.year)), axisTick: { show: false }, axisLine: { show: false }, axisLabel: { color: t.muted } },
    yAxis: { type: 'value', name: 'тыс. м²', nameTextStyle: { color: t.muted }, axisLabel: { color: t.muted, formatter: format }, splitLine: { lineStyle: { color: t.line, type: 'dashed' } } },
    series: [{ key: 'completed', name: 'Без переноса', color: '#2c9869' }, { key: 'delayed', name: 'С переносом', color: '#cf5d64' }, { key: 'clarification', name: 'Уточнение', color: '#8993a1' }].map(c => ({ type: 'bar', stack: 'delay', name: c.name, barMaxWidth: 48, itemStyle: { color: c.color }, emphasis: { focus: 'series' }, data: rows.map(r => r[c.key as keyof Delay] == null ? null : r[c.key as keyof Delay]! / 1000) })),
  };
}
