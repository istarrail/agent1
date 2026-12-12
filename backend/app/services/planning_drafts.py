from uuid import uuid4

from fastapi import HTTPException
from sqlalchemy import update

from app.models import PlanningDraft


class PlanningDraftStore:
    def __init__(self, session, user_id: int):
        self.session = session
        self.user_id = user_id

    async def load(self, thread_id: str, revision: int) -> dict:
        async with self.session.begin():
            draft = await self.session.get(PlanningDraft, (self.user_id, thread_id), populate_existing=True)
            if draft is None:
                raise HTTPException(404, "找不到这份规划草稿。")
            if draft.revision != revision:
                raise HTTPException(409, "草稿已更新，请打开最新的规划对话。")
            return draft.constraints

    async def save(self, constraints: dict, thread_id: str | None, revision: int | None) -> dict:
        async with self.session.begin():
            if thread_id is None:
                thread_id = str(uuid4())
                revision = 1
                self.session.add(PlanningDraft(user_id=self.user_id, thread_id=thread_id,
                                               revision=revision, constraints=constraints))
            else:
                result = await self.session.execute(
                    update(PlanningDraft).where(
                        PlanningDraft.user_id == self.user_id,
                        PlanningDraft.thread_id == thread_id,
                        PlanningDraft.revision == revision,
                    ).values(revision=PlanningDraft.revision + 1, constraints=constraints)
                )
                if result.rowcount != 1:
                    raise HTTPException(409, "草稿已被更新，请打开最新的规划对话。")
                revision += 1
        return {"thread_id": thread_id, "revision": revision}
