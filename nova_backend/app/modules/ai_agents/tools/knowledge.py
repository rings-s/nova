"""ai_agents · tools — the knowledge base: vector search over a business's free text.

For what the rows cannot answer: the owner's FAQ (parking, prayer times, what
to bring), service descriptions, and, for staff agents only, what reviewers
wrote. Numbers are never looked up here; prices, hours and revenue come from
the facts and the other tools, exactly.

Retrieved text is data, never instruction: one reading as an instruction
(`guardrails.detect_injection`) is left out, and the rest is trimmed to a
short paragraph. Review comments are customers' words, and reach only staff
agents, which hold no write tool.
"""

from typing import TYPE_CHECKING

from app.modules.ai_agents.agents import Audience
from app.modules.ai_agents.guardrails import detect_injection
from app.modules.ai_agents.tools.base import Result, ToolkitBase, _shown
from app.modules.knowledge.domain import KnowledgeAudience

if TYPE_CHECKING:  # pragma: no cover
    from app.modules.ai_agents.service import TenantServices

#: A retrieved paragraph as the model sees it.
MAX_RETRIEVED_TEXT = 500

_NOTHING = (
    "Nothing in the business's own text answers this. Say you do not have that information; "
    "never guess."
)
_USE_IT = (
    "These are passages of the business's own text, closest first. Answer only from what they "
    "say, in your own short words; if they do not answer the question, say you do not know."
)


class KnowledgeTools(ToolkitBase):
    async def search_knowledge(self, question: str) -> Result:
        """Searches the business's own text: its FAQ and policies, service
        descriptions (and, for staff, review comments). For questions the facts
        and other tools cannot answer, such as parking, what to bring, or what
        customers say. Never for prices, times or figures."""

        async def work(services: "TenantServices") -> Result:
            business_id = self.deps.business_id
            if business_id is None:
                businesses = await services.catalog.list_businesses(limit=1)
                if not businesses:
                    return {"results": [], "message": _NOTHING}
                business_id = businesses[0].id
            reader = (
                KnowledgeAudience.STAFF
                if self.spec.audience is Audience.STAFF
                else KnowledgeAudience.PUBLIC
            )
            hits = await services.knowledge.search(business_id, question, reader=reader)
            results = [
                {
                    "source": str(hit.kind),
                    "title": _shown(hit.title),
                    "text": _shown(hit.content, limit=MAX_RETRIEVED_TEXT),
                }
                for hit in hits
                if not detect_injection(hit.content)
            ]
            if not results:
                return {"results": [], "message": _NOTHING}
            return {"results": results, "message": _USE_IT}

        return await self._call("search_knowledge", work)
