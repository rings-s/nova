/**
 * knowledge — nova_backend/app/modules/knowledge/router.py (ADR-0020)
 *
 * The business's FAQ for its assistant, and what the assistant would find for
 * a question. Every route needs `manage_catalog`: the FAQ is part of what the
 * business tells customers. Prices and hours stay in the catalog, which the
 * assistant reads exactly; the FAQ is for everything the records cannot say.
 */
import { http, tenantPath } from './client.js';

/**
 * @typedef {Object} KnowledgeDocument
 * @property {string} business_id
 * @property {string} body
 * @property {string|null} updated_at
 */

/**
 * @typedef {Object} KnowledgeHit
 * @property {'faq'|'business_description'|'service_description'|'review'} kind
 * @property {string} source_id
 * @property {string} title
 * @property {string} content
 * @property {number} distance cosine distance: smaller is closer
 */

/** @param {string} tenantId @param {string} businessId */
const base = (tenantId, businessId) => tenantPath(tenantId, `/knowledge/businesses/${businessId}`);

/**
 * @param {string} tenantId @param {string} businessId
 * @returns {Promise<KnowledgeDocument>}
 */
export function getKnowledgeDocument(tenantId, businessId) {
	return http.get(`${base(tenantId, businessId)}/document`);
}

/**
 * @param {string} tenantId @param {string} businessId @param {string} body
 * @returns {Promise<KnowledgeDocument>}
 */
export function saveKnowledgeDocument(tenantId, businessId, body) {
	return http.put(`${base(tenantId, businessId)}/document`, { body });
}

/**
 * @param {string} tenantId @param {string} businessId @param {string} q
 * @returns {Promise<KnowledgeHit[]>}
 */
export function searchKnowledge(tenantId, businessId, q) {
	return http.get(`${base(tenantId, businessId)}/search`, { query: { q } });
}
