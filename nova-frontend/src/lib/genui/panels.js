import { t, m, i18n, intlLocale } from '$lib/i18n/index.svelte.js';
import { formatKpi, kpiMeta } from '$lib/components/analytics/kpis.js';
import { formatDate } from '$lib/utils/datetime.js';
/**
 * A staff agent's panels (`ai_agents/panels.py`) as the reader sees them:
 * every key labelled in the app's language, every value formatted. What
 * `program.js` puts on screen, through OpenUI.
 */

/** Panel titles. A breakdown's is `breakdown_<dimension>`. */
const TITLES = /** @type {Record<string, string>} */ ({
	overview: m('Overview'),
	financial_summary: m('Money in and out'),
	breakdown_service: m('By service'),
	breakdown_provider: m('By provider'),
	breakdown_source: m('By source'),
	breakdown_location: m('By branch'),
	day: m('The day'),
	next_up: m('Next up'),
	free_gaps: m('Free gaps'),
	queue: m('Walk-in line'),
	listing_gaps: m('Listing gaps'),
	unbookable_services: m('Services nobody can book'),
	providers_without_hours: m('Providers without working hours'),
	missing_translations: m('Missing text'),
	unplaced_branches: m('Branches not on the map')
});

/** Figure labels the analytics KPIs don't already have. */
const LABELS = /** @type {Record<string, string>} */ ({
	payouts_net: m('Paid out'),
	invoiced_total: m('Invoiced by Nuvyra'),
	outstanding_total: m('Outstanding'),
	outstanding_invoices: m('Unpaid invoices'),
	appointments: m('Appointments'),
	cancelled_or_no_show: m('Cancelled or no-show'),
	waiting: m('Waiting'),
	unbookable_services: m('Unbookable services'),
	missing_translations: m('Missing text'),
	providers_without_hours: m('Without hours'),
	unplaced_branches: m('Not on the map'),
	photos: m('Photos')
});

/** Queue and booking statuses a row may carry. */
const STATUSES = /** @type {Record<string, string>} */ ({
	waiting: m('Waiting'),
	called: m('Called'),
	checked_in: m('Checked in'),
	in_service: m('In service'),
	missed: m('Missed')
});

/**
 * @typedef {Object} ShownPanel
 * @property {'stats'|'list'} kind
 * @property {string} title
 * @property {string} subtitle The branch, and the dates it covers.
 * @property {{ label: string, value: string }[]} stats
 * @property {{ title: string, detail: string, meta: string }[]} rows
 * @property {string} more "+4 more" when the list was cut, else ''.
 */

/**
 * A panel figure as `formatKpi` takes one: it has a KPI's value and unit.
 * @param {string} value @param {string} unit
 * @returns {import('../api/analytics.js').Kpi}
 */
const asKpi = (value, unit) =>
	/** @type {import('../api/analytics.js').Kpi} */ (
		/** @type {unknown} */ ({ metric: '', value, unit, sample_size: 0, suppressed: false })
	);

/** @param {string} day */
const date = (day) => formatDate(`${day}T00:00:00Z`, i18n.locale, { timeZone: 'UTC' });

/**
 * @param {import('../api/ai.js').AiPanel} panel
 * @returns {ShownPanel}
 */
export function showPanel(panel) {
	const currency = panel.currency ?? 'SAR';
	const tag = intlLocale(i18n.locale);
	const span =
		panel.date_from && panel.date_to
			? panel.date_from === panel.date_to
				? date(panel.date_from)
				: `${date(panel.date_from)} – ${date(panel.date_to)}`
			: '';
	const title = TITLES[panel.title];
	const money = (/** @type {string|null} */ value) =>
		value && panel.currency
			? (formatKpi(asKpi(value, 'money'), { currency }) ?? value)
			: (value ?? '');
	const isBreakdown = panel.title.startsWith('breakdown_');
	const isQueue = panel.title === 'queue';

	return {
		kind: panel.kind === 'list' ? 'list' : 'stats',
		title: title ? t(title) : panel.title.replaceAll('_', ' '),
		subtitle: [panel.subject, span].filter(Boolean).join(' · '),
		stats: panel.stats.map((stat) => ({
			label: LABELS[stat.key] ? t(LABELS[stat.key]) : t(kpiMeta(stat.key).label),
			value: formatKpi(asKpi(stat.value, stat.unit), { currency, compact: true }) ?? stat.value
		})),
		rows: panel.rows.map((row) => ({
			title: row.title,
			detail: isBreakdown ? money(row.detail) : (row.detail ?? ''),
			meta: isBreakdown
				? row.meta
					? t('{n} bookings', { n: new Intl.NumberFormat(tag).format(Number(row.meta)) })
					: ''
				: isQueue
					? [
							row.status && STATUSES[row.status] ? t(STATUSES[row.status]) : '',
							row.meta ? t('~{minutes} min', { minutes: row.meta }) : ''
						]
							.filter(Boolean)
							.join(' · ')
					: (row.meta ?? '')
		})),
		more:
			panel.total && panel.total > panel.rows.length
				? t('+{n} more', { n: panel.total - panel.rows.length })
				: ''
	};
}
