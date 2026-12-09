/**
 * Apple Pay's domain check: Apple fetches this file to confirm the site may
 * show Apple Pay for the merchant (Moyasar's, on Nuvyra's account).
 *
 * The file is per domain and comes from the Moyasar dashboard (Settings > Apple
 * Pay), so it is read from the private env `APPLE_PAY_DOMAIN_ASSOCIATION` rather
 * than committed. Unset, 404, and Apple Pay stays off at the API too
 * (`MOYASAR_APPLE_PAY_LABEL`).
 */
import { error } from '@sveltejs/kit';
import { env } from '$env/dynamic/private';

export const prerender = false;

export function GET() {
	const association = env.APPLE_PAY_DOMAIN_ASSOCIATION?.trim();
	if (!association) error(404, 'Not found');
	return new Response(association, {
		headers: {
			'content-type': 'text/plain; charset=utf-8',
			'cache-control': 'public, max-age=3600'
		}
	});
}
