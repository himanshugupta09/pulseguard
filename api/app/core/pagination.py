import base64
from datetime import datetime
from typing import Annotated
from uuid import UUID

from fastapi import HTTPException, Query
from sqlalchemy import and_, or_
from sqlalchemy.ext.asyncio import AsyncEngine

from .database import utc_timestamp

PageLimit = Annotated[int, Query(ge=1, le=100)]
PageCursor = Annotated[str | None, Query(max_length=256)]


async def load_page(
    database: AsyncEngine, query, timestamp, key, limit: int, cursor: str | None
) -> dict:
    if cursor is not None:
        try:
            value = base64.b64decode(cursor, altchars=b"-_", validate=True).decode(
                "ascii"
            )
            time_value, id_value = value.split("|")
            anchor = datetime.fromisoformat(time_value)
            if anchor.tzinfo is None:
                raise ValueError("Cursor timestamp must include a timezone")
            anchor = utc_timestamp(anchor)
            anchor_id = UUID(id_value)
        except (ValueError, OverflowError) as exc:
            raise HTTPException(422, "Invalid pagination cursor") from exc
        query = query.where(
            or_(timestamp < anchor, and_(timestamp == anchor, key < anchor_id))
        )

    async with database.connect() as connection:
        rows = (
            (
                await connection.execute(
                    query.order_by(timestamp.desc(), key.desc()).limit(limit + 1)
                )
            )
            .mappings()
            .all()
        )
    next_cursor = None
    if len(rows) > limit:
        last = rows[limit - 1]
        value = f"{utc_timestamp(last[timestamp]).isoformat()}|{last[key]}"
        next_cursor = base64.urlsafe_b64encode(value.encode("ascii")).decode("ascii")
    return {"items": rows[:limit], "next_cursor": next_cursor}
