/**
 * The components an agent's reply may use, as OpenUI sees them
 * (@openuidev/svelte-lang). The browser renders with this library.
 *
 * Today the program is built by `program.js` from the server's structured
 * reply, not written by the model: the booking, grounding and language
 * guardrails (ADR-0015, docs/13) all run on that reply. Descriptions are
 * still written for a model, so a later step can prompt for programs without
 * changing the vocabulary.
 */
import { createLibrary, defineComponent } from '@openuidev/svelte-lang';
import { z } from 'zod';
import Reply from './Reply.svelte';
import Paragraph from './Paragraph.svelte';
import Caption from './Caption.svelte';
import Notice from './Notice.svelte';
import Offer from './Offer.svelte';
import Proposal from './Proposal.svelte';
import Suggestions from './Suggestions.svelte';
import Stats from './Stats.svelte';
import Stat from './Stat.svelte';
import List from './List.svelte';
import ListRow from './ListRow.svelte';

export const ParagraphDef = defineComponent({
	name: 'Paragraph',
	description: "The assistant's answer as plain text.",
	props: z.object({ text: z.string() }),
	component: Paragraph
});

export const CaptionDef = defineComponent({
	name: 'Caption',
	description: 'A small gray line under an answer, such as where it was read from.',
	props: z.object({ text: z.string() }),
	component: Caption
});

export const NoticeDef = defineComponent({
	name: 'Notice',
	description: 'A highlighted note. Use `warning` for something the reader must act on.',
	props: z.object({ text: z.string(), tone: z.enum(['info', 'warning']).optional() }),
	component: Notice
});

export const OfferDef = defineComponent({
	name: 'Offer',
	description:
		'A time held for the customer. `confirmLabel` shows the "book it" button; leave it null for an offer that can no longer be confirmed.',
	props: z.object({
		time: z.string(),
		detail: z.string(),
		token: z.string(),
		confirmLabel: z.string().nullable().optional()
	}),
	component: Offer
});

export const ProposalDef = defineComponent({
	name: 'Proposal',
	description: 'A suggested action. It changes nothing by itself.',
	props: z.object({
		title: z.string(),
		rationale: z.string(),
		basis: z.string(),
		note: z.string()
	}),
	component: Proposal
});

export const SuggestionsDef = defineComponent({
	name: 'Suggestions',
	description: 'Follow-up questions the reader can send with one press.',
	props: z.object({ items: z.array(z.string()) }),
	component: Suggestions
});

export const StatDef = defineComponent({
	name: 'Stat',
	description: 'One figure: its label and its value, already formatted.',
	props: z.object({ label: z.string(), value: z.string() }),
	component: Stat
});

export const StatsDef = defineComponent({
	name: 'Stats',
	description: 'A card of figures a tool returned, with a title and the period they cover.',
	props: z.object({ title: z.string(), subtitle: z.string(), items: z.array(StatDef.ref) }),
	component: Stats
});

export const ListRowDef = defineComponent({
	name: 'ListRow',
	description: 'One row of a list: a name or time, a detail line, and a short note on the end.',
	props: z.object({ title: z.string(), detail: z.string(), meta: z.string() }),
	component: ListRow
});

export const ListDef = defineComponent({
	name: 'List',
	description: 'A short list a tool returned. `more` says how many were left out, or is empty.',
	props: z.object({
		title: z.string(),
		subtitle: z.string(),
		rows: z.array(ListRowDef.ref),
		more: z.string()
	}),
	component: List
});

const Block = z.union([
	StatsDef.ref,
	ListDef.ref,
	ParagraphDef.ref,
	CaptionDef.ref,
	NoticeDef.ref,
	OfferDef.ref,
	ProposalDef.ref,
	SuggestionsDef.ref
]);

export const ReplyDef = defineComponent({
	name: 'Reply',
	description: 'Root of every answer: its blocks, top to bottom.',
	props: z.object({ children: z.array(Block) }),
	component: Reply
});

export const library = createLibrary({
	root: 'Reply',
	components: [
		ReplyDef,
		ParagraphDef,
		StatsDef,
		StatDef,
		ListDef,
		ListRowDef,
		CaptionDef,
		NoticeDef,
		OfferDef,
		ProposalDef,
		SuggestionsDef
	]
});
