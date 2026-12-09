/**
 * Turns the server's structured reply into an OpenUI Lang program.
 *
 * Pure: the caller passes every user-facing string already translated and
 * formatted (`labels`, `format`), so this file imports neither i18n nor
 * dates and can run under Node.
 *
 * Only what has no richer native component goes in the program. QR tickets
 * and charts stay Svelte components beside it: a ticket's `qr_payload` is a
 * check-in credential and a chart needs the analytics client.
 */

/** An OpenUI string literal. JSON escaping is valid OpenUI string syntax. @param {string} s */
const str = (s) => JSON.stringify(String(s));

/**
 * @typedef {Object} ProgramLabels
 * @property {string} followUp Shown only when the handoff reached the business's inbox.
 * @property {string} proposalNote
 * @property {string} confirm "Yes, book it"
 * @property {string} sources Already joined and formatted, or ''.
 * @property {(hold: { starts_at: string, expires_at: string }) => { time: string, detail: string }} hold
 * @property {(place: { place_in_line: number, estimated_wait_minutes: number|null }) => string} queue
 * @property {(pending: { starts_at: string }) => string} cancel
 * @property {(metric: string) => string} basis
 * @property {(panel: import('../api/ai.js').AiPanel) => import('./panels.js').ShownPanel} [panel]
 *   Labels and formats a staff agent's panel; without it, panels are left out.
 */

/**
 * @param {import('../api/ai.js').AiChatResponse} r
 * @param {{ labels: ProgramLabels, canConfirm: boolean, canSuggest: boolean }} options
 *   `canConfirm`: this is the newest reply and no booking came back with it.
 *   `canSuggest`: the newest reply, and no turn is pending.
 * @returns {string}
 */
export function buildProgram(r, { labels, canConfirm, canSuggest }) {
	/** @type {string[]} */
	const lines = [];
	/** @type {string[]} */
	const blocks = [];
	let n = 0;
	/** @param {string} expression */
	const add = (expression) => {
		const name = `b${n++}`;
		lines.push(`${name} = ${expression}`);
		blocks.push(name);
	};

	add(`Paragraph(${str(r.reply)})`);
	// What the tools read, as cards: the reply says what they mean.
	const showPanel = r.degraded ? undefined : labels.panel;
	for (const panel of showPanel ? (r.panels ?? []) : []) {
		const shown = /** @type {NonNullable<typeof showPanel>} */ (showPanel)(panel);
		/** @param {string} expression */
		const named = (expression) => {
			const name = `p${n++}`;
			lines.push(`${name} = ${expression}`);
			return name;
		};
		if (shown.kind === 'stats' && shown.stats.length) {
			const items = shown.stats.map((s) => named(`Stat(${str(s.label)}, ${str(s.value)})`));
			add(`Stats(${str(shown.title)}, ${str(shown.subtitle)}, [${items.join(', ')}])`);
		} else if (shown.kind === 'list' && shown.rows.length) {
			const rows = shown.rows.map((row) =>
				named(`ListRow(${str(row.title)}, ${str(row.detail)}, ${str(row.meta)})`)
			);
			add(
				`List(${str(shown.title)}, ${str(shown.subtitle)}, [${rows.join(', ')}], ${str(shown.more)})`
			);
		}
	}
	if (!r.degraded && labels.sources) add(`Caption(${str(labels.sources)})`);
	if (r.follow_up_opened) add(`Notice(${str(labels.followUp)}, "warning")`);

	for (const hold of r.held_slots) {
		const { time, detail } = labels.hold(hold);
		add(
			`Offer(${str(time)}, ${str(detail)}, ${str(hold.hold_token)}, ${
				canConfirm ? str(labels.confirm) : 'null'
			})`
		);
	}
	for (const place of r.queue_places) add(`Notice(${str(labels.queue(place))}, "info")`);
	for (const pending of r.pending_cancellations) {
		add(`Notice(${str(labels.cancel(pending))}, "warning")`);
	}
	for (const action of r.proposed_actions) {
		add(
			`Proposal(${str(action.title)}, ${str(action.rationale)}, ${str(
				labels.basis(action.metric)
			)}, ${str(labels.proposalNote)})`
		);
	}
	if (canSuggest && r.suggested_actions.length) {
		add(`Suggestions([${r.suggested_actions.map(str).join(', ')}])`);
	}

	return [`root = Reply([${blocks.join(', ')}])`, ...lines].join('\n');
}
