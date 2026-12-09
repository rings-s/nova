/**
 * A provider's weekly working hours, between the catalog form (one opening and
 * one closing time per day) and the API's windows (`PUT /schedules/providers/{id}`,
 * `booking/schemas.py::WorkingWindowIn`: weekday 0 = Monday, minutes from local
 * midnight, each window ending after it starts and within its day).
 *
 * Two closing times the API cannot take as typed, both common in GCC salons:
 * - "00:00" means closing at midnight, so it is sent as minute 1440, the end
 *   of the day, never 0.
 * - A closing time earlier than the opening time runs past midnight
 *   (16:00 – 01:00). It is sent as two windows, 16:00–24:00 that day and
 *   00:00–01:00 the next, and read back as the one row it was typed as.
 *
 * No `$lib/i18n` import: a Node-run e2e spec imports this module. Problems come
 * back as codes (`missing_time`, `same_time`, `runs_into_next_day`) for the
 * page to word.
 */

export const MINUTES_PER_DAY = 1440;

/**
 * @typedef {{ weekday: number, open: boolean, start: string, end: string }} HoursRow
 * @typedef {{ weekday: number, start_minute: number, end_minute: number }} Window
 */

/** `HH:MM` (or `HH:MM:SS`) to minutes from midnight; null for an empty or malformed time. @param {string} hhmm */
function minutesOf(hhmm) {
	const match = /^(\d{1,2}):(\d{2})/.exec(hhmm ?? '');
	if (!match) return null;
	const hours = Number(match[1]);
	const minutes = Number(match[2]);
	if (hours > 23 || minutes > 59) return null;
	return hours * 60 + minutes;
}

/** Minutes from midnight to `HH:MM`; the end of the day (1440) reads as "00:00". @param {number} minutes */
function timeOf(minutes) {
	const wrapped = ((minutes % MINUTES_PER_DAY) + MINUTES_PER_DAY) % MINUTES_PER_DAY;
	const hours = String(Math.floor(wrapped / 60)).padStart(2, '0');
	return `${hours}:${String(wrapped % 60).padStart(2, '0')}`;
}

/**
 * The windows to send for the form's rows, or the first problem with them.
 * @param {HoursRow[]} rows
 * @returns {{ windows: Window[], problem: null } | { windows: null, problem: { weekday: number, code: 'missing_time'|'same_time'|'runs_into_next_day' } }}
 */
export function rowsToWindows(rows) {
	/** @type {Window[]} */
	const windows = [];
	for (const row of rows.filter((r) => r.open)) {
		const start = minutesOf(row.start);
		const end = minutesOf(row.end);
		if (start === null || end === null) {
			return {
				windows: null,
				problem: { weekday: row.weekday, code: 'missing_time' }
			};
		}
		if (start === end) {
			return {
				windows: null,
				problem: { weekday: row.weekday, code: 'same_time' }
			};
		}
		if (end === 0 || end > start) {
			windows.push({
				weekday: row.weekday,
				start_minute: start,
				end_minute: end || MINUTES_PER_DAY
			});
		} else {
			// Past midnight: the rest of this day, then the start of the next.
			windows.push({ weekday: row.weekday, start_minute: start, end_minute: MINUTES_PER_DAY });
			windows.push({ weekday: (row.weekday + 1) % 7, start_minute: 0, end_minute: end });
		}
	}
	const sorted = windows.toSorted(
		(a, b) => a.weekday - b.weekday || a.start_minute - b.start_minute
	);
	for (let i = 1; i < sorted.length; i++) {
		const [earlier, later] = [sorted[i - 1], sorted[i]];
		if (earlier.weekday === later.weekday && later.start_minute < earlier.end_minute) {
			// Only a shift carried past midnight can run into the next day's hours.
			return {
				windows: null,
				problem: {
					weekday: (later.weekday + 6) % 7,
					code: 'runs_into_next_day'
				}
			};
		}
	}
	return { windows: sorted, problem: null };
}

/**
 * The form's seven rows for a saved schedule. A day's window running to
 * midnight and the next day's starting at midnight are read as one row past
 * midnight. `splitShifts` is true when a day has more windows than one row can
 * show; saving the form keeps one window for that day.
 * @param {Window[]} windows
 * @returns {{ rows: HoursRow[], splitShifts: boolean }}
 */
export function windowsToRows(windows) {
	/** @type {HoursRow[]} */
	const rows = Array.from({ length: 7 }, (_, weekday) => ({
		weekday,
		open: false,
		start: '09:00',
		end: '17:00'
	}));
	const byDay = Array.from({ length: 7 }, (_, weekday) =>
		windows.filter((w) => w.weekday === weekday).toSorted((a, b) => a.start_minute - b.start_minute)
	);
	// The early-morning window that continues the day before's shift, per day.
	const carried = byDay.map((day, weekday) => {
		const first = day[0];
		const previous = byDay[(weekday + 6) % 7];
		const runsToMidnight = previous.at(-1)?.end_minute === MINUTES_PER_DAY;
		// Not a 24-hour day carried into itself, and not when the previous day
		// is only that carry-over (a shift that started at 00:00 is its own).
		return first?.start_minute === 0 && runsToMidnight && previous.at(-1)?.start_minute !== 0
			? first
			: null;
	});
	let splitShifts = false;
	byDay.forEach((day, weekday) => {
		const own = day.filter((w) => w !== carried[weekday]);
		if (own.length === 0) return;
		if (own.length > 1) splitShifts = true;
		// One row shows the day's first window, past midnight when it carries on.
		const first = own[0];
		const next = carried[(weekday + 1) % 7];
		const carriesOn = own.length === 1 && next !== null && first.end_minute === MINUTES_PER_DAY;
		const row = rows[weekday];
		row.open = true;
		row.start = timeOf(first.start_minute);
		row.end = timeOf(carriesOn ? next.end_minute : first.end_minute);
	});
	return { rows, splitShifts };
}
