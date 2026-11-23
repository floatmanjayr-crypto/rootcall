from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.core.deps import get_current_active_user
from app.database import get_db
from app.models.user import User
from app.services import legal_documents as legal
from app.services.customer_onboarding import next_url

router = APIRouter(prefix="/api/legal", tags=["legal"])


class Accept(BaseModel):
    accepted: list[str] = Field(default_factory=list, max_length=20)
    marketing: bool = False


def client_ip(request: Request) -> str:
    forwarded = request.headers.get("x-forwarded-for", "")
    if forwarded:
        return forwarded.split(",")[0].strip()
    return request.client.host if request.client else ""


@router.get("/documents")
def list_documents():
    return {"version": legal.DOCUMENT_VERSION, "documents": [
        {"key": doc["key"], "title": doc["title"], "summary": doc["summary"]} for doc in legal.DOCUMENTS
    ]}


@router.get("/documents/{key}")
def read_document(key: str):
    if key not in legal.BY_KEY:
        raise HTTPException(status_code=404, detail="Document not found.")
    doc = legal.BY_KEY[key]
    return {"key": key, "title": doc["title"], "version": legal.DOCUMENT_VERSION,
            "text": legal.document_text(key)}


@router.get("/status")
def acceptance_status(user: User = Depends(get_current_active_user), db: Session = Depends(get_db)):
    done = legal.accepted_keys(db, user.id)
    needed = legal.keys_needed_for(user)
    return {
        "version": legal.DOCUMENT_VERSION,
        "stage": "setup" if needed == legal.REQUIRED_KEYS else "checkout",
        "all_accepted": set(needed) <= done,
        "everything_accepted": set(legal.REQUIRED_KEYS) <= done,
        "documents": [{"key": doc["key"], "title": doc["title"], "summary": doc["summary"],
                       "accepted": doc["key"] in done}
                      for doc in legal.DOCUMENTS if doc["key"] in needed],
        "marketing": legal.MARKETING_KEY in done,
    }


@router.post("/accept")
def accept(body: Accept, request: Request, user: User = Depends(get_current_active_user),
           db: Session = Depends(get_db)):
    needed = legal.keys_needed_for(user)
    missing = [key for key in needed if key not in set(body.accepted) and key not in legal.accepted_keys(db, user.id)]
    if missing:
        titles = ", ".join(legal.BY_KEY[key]["title"] for key in missing)
        raise HTTPException(status_code=422, detail=f"Please accept every required agreement. Missing: {titles}.")
    keys = [key for key in needed if key in set(body.accepted)]
    legal.record_acceptance(db, user.id, keys, body.marketing,
                            client_ip(request), request.headers.get("user-agent", ""))
    return {"all_accepted": True, "next_url": next_url(db, user.id)}
