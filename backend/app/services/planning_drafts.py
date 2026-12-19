from dataclasses import replace
from uuid import uuid4

from fastapi import HTTPException
from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError

from app.agent.contracts import AgentResult
from app.models import PlanningDraft, PlanningSubmission, User
from app.services.receipts import restore_result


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
            return await self._save(constraints, thread_id, revision)

    async def _save(self, constraints: dict, thread_id: str | None, revision: int | None) -> dict:
        if thread_id is None:
            thread_id = str(uuid4())
            revision = 1
            self.session.add(
                PlanningDraft(
                    user_id=self.user_id, thread_id=thread_id, revision=revision, constraints=constraints
                )
            )
        else:
            result = await self.session.execute(
                update(PlanningDraft)
                .where(
                    PlanningDraft.user_id == self.user_id,
                    PlanningDraft.thread_id == thread_id,
                    PlanningDraft.revision == revision,
                )
                .values(revision=PlanningDraft.revision + 1, constraints=constraints)
            )
            if result.rowcount != 1:
                raise HTTPException(409, "草稿已被更新，请打开最新的规划对话。")
            revision += 1
        return {"thread_id": thread_id, "revision": revision}

    async def _receipt(self, request_id: str, query_hash: str) -> AgentResult | None:
        row = await self.session.get(PlanningSubmission, (self.user_id, request_id))
        if row is None:
            return None
        if row.query_hash != query_hash:
            raise HTTPException(409, "此提交编号已用于另一条规划请求。")
        return restore_result(row.result)

    async def replay(self, request_id: str, query_hash: str) -> AgentResult | None:
        async with self.session.begin():
            return await self._receipt(request_id, query_hash)

    async def complete(
        self,
        constraints: dict,
        result: AgentResult,
        *,
        thread_id: str | None,
        revision: int | None,
        previous: dict | None,
        request_id: str,
        query_hash: str,
    ) -> AgentResult:
        try:
            async with self.session.begin():
                owner = await self.session.scalar(
                    select(User.id).where(User.id == self.user_id).with_for_update()
                )
                if owner is None:
                    raise HTTPException(404, "用户不存在")
                if receipt := await self._receipt(request_id, query_hash):
                    return receipt
                if thread_id is not None and constraints == previous:
                    # No-op submissions still require the original revision to be current.
                    draft = await self.session.get(
                        PlanningDraft, (self.user_id, thread_id), populate_existing=True, with_for_update=True
                    )
                    if draft is None or draft.revision != revision:
                        raise HTTPException(409, "草稿已被更新，请打开最新的规划对话。")
                    ref = {"thread_id": thread_id, "revision": revision}
                else:
                    ref = await self._save(constraints, thread_id, revision)
                    if thread_id is not None:
                        saved = await self.session.get(
                            PlanningDraft, (self.user_id, thread_id), populate_existing=True
                        )
                        if (
                            saved is None
                            or saved.revision != revision + 1
                            or saved.constraints != constraints
                        ):
                            raise HTTPException(409, "未能确认草稿修改，请重新打开最新行程。")
                result = replace(result, data={**(result.data or {}), "draft": ref})
                self.session.add(
                    PlanningSubmission(
                        user_id=self.user_id,
                        request_id=request_id,
                        query_hash=query_hash,
                        result=result.as_dict(),
                    )
                )
                await self.session.flush()
                return result
        except IntegrityError:
            if receipt := await self.replay(request_id, query_hash):
                return receipt
            raise
