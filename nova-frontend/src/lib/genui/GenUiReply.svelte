<script>
	/**
	 * One assistant reply, drawn by OpenUI from a program built out of the
	 * server's structured answer (`program.js`). The program is complete when
	 * it arrives, so nothing streams.
	 *
	 * Buttons come back through `onAction`: `confirm_hold` carries the hold
	 * token (the only thing the agent books on), `suggest` a follow-up question.
	 */
	import { Renderer } from '@openuidev/svelte-lang';
	import { library } from './library.js';

	/** @type {{ program: string, onconfirm: (token: string) => void, onsuggest: (text: string) => void }} */
	let { program, onconfirm, onsuggest } = $props();

	/** @param {import('@openuidev/svelte-lang').ActionEvent} event */
	function onAction(event) {
		const params = event.params ?? {};
		if (event.type === 'confirm_hold') onconfirm(String(params.token));
		else if (event.type === 'suggest') onsuggest(String(params.text));
	}
</script>

<Renderer response={program} {library} isStreaming={false} {onAction} />
