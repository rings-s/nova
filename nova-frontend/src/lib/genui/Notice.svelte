<script>
	import Alert from '$lib/components/ui/Alert.svelte';
	let { props } = $props();
</script>

<Alert tone={props.tone}>{props.text}</Alert>
