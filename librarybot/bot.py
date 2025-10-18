import asyncio
import datetime as dt
import os
from typing import Optional, Set

from aiogram import Bot, Dispatcher
from aiogram.filters import Command
from aiogram.types import Message
from sqlalchemy import (
    Column, Integer, String, DateTime, Text, ForeignKey, create_engine, select, func
)
from sqlalchemy.orm import declarative_base, relationship, Session

# ===================== CONFIG =====================
BOT_TOKEN = os.getenv("BOT_TOKEN")
if not BOT_TOKEN:
    raise RuntimeError("BOT_TOKEN is not set")

def parse_ids(env_value: str | None) -> Set[int]:
    if not env_value:
        return set()
    out = set()
    for chunk in env_value.split(","):
        chunk = chunk.strip()
        if chunk.isdigit():
            out.add(int(chunk))
    return out

ALLOWED_USER_IDS = parse_ids(os.getenv("ALLOWED_USER_IDS", ""))  # "111,222"
if not ALLOWED_USER_IDS:
    raise RuntimeError("ALLOWED_USER_IDS is not set (comma-separated Telegram user IDs)")

DB_PATH = os.getenv("DB_PATH", "library.db")
engine = create_engine(f"sqlite:///{DB_PATH}", echo=False, future=True)
Base = declarative_base()

# ===================== MODELS =====================
class User(Base):
    __tablename__ = "users"
    id = Column(Integer, primary_key=True)
    tg_id = Column(Integer, unique=True, index=True, nullable=False)
    name = Column(String(100), nullable=False)

    readings = relationship("Reading", back_populates="user")
    reviews = relationship("Review", back_populates="user")

class Book(Base):
    __tablename__ = "books"
    id = Column(Integer, primary_key=True)
    title = Column(String(255), nullable=False)
    author = Column(String(255), nullable=False)
    total_pages = Column(Integer, nullable=True)

    readings = relationship("Reading", back_populates="book")
    reviews = relationship("Review", back_populates="book")

class Reading(Base):
    __tablename__ = "readings"
    id = Column(Integer, primary_key=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    book_id = Column(Integer, ForeignKey("books.id"), nullable=False)
    started_at = Column(DateTime, nullable=False, default=func.now())
    finished_at = Column(DateTime, nullable=True)
    last_page = Column(Integer, nullable=False, default=0)

    user = relationship("User", back_populates="readings")
    book = relationship("Book", back_populates="readings")
    notes = relationship("Note", back_populates="reading", cascade="all, delete-orphan")

class Note(Base):
    __tablename__ = "notes"
    id = Column(Integer, primary_key=True)
    reading_id = Column(Integer, ForeignKey("readings.id"), nullable=False)
    created_at = Column(DateTime, nullable=False, default=func.now())
    page = Column(Integer, nullable=True)
    text = Column(Text, nullable=False)

    reading = relationship("Reading", back_populates="notes")

class Review(Base):
    __tablename__ = "reviews"
    id = Column(Integer, primary_key=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    book_id = Column(Integer, ForeignKey("books.id"), nullable=False)
    created_at = Column(DateTime, nullable=False, default=func.now())
    rating = Column(Integer, nullable=True)  # 1..10
    text = Column(Text, nullable=False)

    user = relationship("User", back_populates="reviews")
    book = relationship("Book", back_populates="reviews")

Base.metadata.create_all(engine)

# ===================== HELPERS =====================
def ensure_access(message: Message):
    if message.from_user.id not in ALLOWED_USER_IDS:
        raise PermissionError("not allowed")

def get_or_create_user(session: Session, tg_id: int, name: str) -> User:
    u = session.scalar(select(User).where(User.tg_id == tg_id))
    if not u:
        u = User(tg_id=tg_id, name=name or f"user_{tg_id}")
        session.add(u)
        session.commit()
    return u

def parse_split(text: str, sep=";;"):
    body = text.split(maxsplit=1)
    if len(body) < 2:
        return []
    payload = body[1].strip()
    return [p.strip() for p in payload.split(sep)]

def parse_int_safe(s: Optional[str]) -> Optional[int]:
    try:
        return int(s) if s is not None else None
    except:
        return None

# ===================== BOT =====================
dp = Dispatcher()

@dp.message(Command("start"))
async def cmd_start(m: Message):
    try:
        ensure_access(m)
    except PermissionError:
        await m.answer("Доступ запрещен.")
        return

    with Session(engine) as ses:
        get_or_create_user(ses, m.from_user.id, m.from_user.full_name)
    await m.answer(
        "Привет. Я библиотекарь. Команды:\n"
        "/addbook <название> ;; <автор> [;; <страниц>]\n"
        "/books — список книг\n"
        "/startread <book_id>\n"
        "/progress <book_id> <страница>\n"
        "/finish <book_id>\n"
        "/note_add <book_id> [<страница>] ;; <текст>\n"
        "/notes <book_id>\n"
        "/note_del <note_id>\n"
        "/review_add <book_id> [<оценка 1-10>] ;; <текст>\n"
        "/reviews <book_id>\n"
        "/stats"
    )

@dp.message(Command("addbook"))
async def cmd_addbook(m: Message):
    try:
        ensure_access(m)
    except PermissionError:
        await m.answer("Нет доступа.")
        return

    parts = parse_split(m.text)
    if len(parts) < 2:
        await m.answer("Формат: /addbook Название ;; Автор [;; Страниц]")
        return

    title = parts[0]
    author = parts[1]
    total_pages = parse_int_safe(parts[2]) if len(parts) > 2 else None

    with Session(engine) as ses:
        b = Book(title=title, author=author, total_pages=total_pages)
        ses.add(b)
        ses.commit()
        await m.answer(f"Книга добавлена: [{b.id}] {b.title} — {b.author} "
                       f"{f'({b.total_pages} стр.)' if b.total_pages else ''}")

@dp.message(Command("books"))
async def cmd_books(m: Message):
    try:
        ensure_access(m)
    except PermissionError:
        await m.answer("Нет доступа.")
        return

    with Session(engine) as ses:
        rows = ses.scalars(select(Book).order_by(Book.id.desc())).all()
        if not rows:
            await m.answer("Книг нет. Добавь через /addbook.")
            return
        out = []
        for b in rows:
            meta = f" — {b.author}"
            if b.total_pages:
                meta += f" ({b.total_pages} стр.)"
            out.append(f"[{b.id}] {b.title}{meta}")
        await m.answer("\n".join(out))

@dp.message(Command("startread"))
async def cmd_startread(m: Message):
    try:
        ensure_access(m)
    except PermissionError:
        await m.answer("Нет доступа.")
        return

    args = m.text.split()
    if len(args) < 2 or not args[1].isdigit():
        await m.answer("Формат: /startread <book_id>")
        return

    book_id = int(args[1])
    with Session(engine) as ses:
        user = get_or_create_user(ses, m.from_user.id, m.from_user.full_name)
        book = ses.get(Book, book_id)
        if not book:
            await m.answer("Книга не найдена.")
            return
        r = Reading(user_id=user.id, book_id=book.id, started_at=dt.datetime.utcnow())
        ses.add(r)
        ses.commit()
        await m.answer(f"Старт чтения: [{book.id}] {book.title}.")

@dp.message(Command("progress"))
async def cmd_progress(m: Message):
    try:
        ensure_access(m)
    except PermissionError:
        await m.answer("Нет доступа.")
        return

    args = m.text.split()
    if len(args) < 3 or not args[1].isdigit() or not args[2].isdigit():
        await m.answer("Формат: /progress <book_id> <страница>")
        return

    book_id = int(args[1])
    page = int(args[2])

    with Session(engine) as ses:
        user = get_or_create_user(ses, m.from_user.id, m.from_user.full_name)
        r = ses.scalar(
            select(Reading)
            .where(Reading.user_id == user.id, Reading.book_id == book_id, Reading.finished_at.is_(None))
            .order_by(Reading.id.desc())
        )
        if not r:
            await m.answer("Нет активного чтения. Используй /startread <book_id>.")
            return
        r.last_page = page
        ses.commit()
        await m.answer(f"Прогресс обновлен: страница {page}.")

@dp.message(Command("finish"))
async def cmd_finish(m: Message):
    try:
        ensure_access(m)
    except PermissionError:
        await m.answer("Нет доступа.")
        return

    args = m.text.split()
    if len(args) < 2 or not args[1].isdigit():
        await m.answer("Формат: /finish <book_id>")
        return
    book_id = int(args[1])

    with Session(engine) as ses:
        user = get_or_create_user(ses, m.from_user.id, m.from_user.full_name)
        r = ses.scalar(
            select(Reading)
            .where(Reading.user_id == user.id, Reading.book_id == book_id, Reading.finished_at.is_(None))
            .order_by(Reading.id.desc())
        )
        if not r:
            await m.answer("Активного чтения не найдено.")
            return
        r.finished_at = dt.datetime.utcnow()
        ses.commit()
        await m.answer("Чтение завершено.")

@dp.message(Command("note_add"))
async def cmd_note_add(m: Message):
    try:
        ensure_access(m)
    except PermissionError:
        await m.answer("Нет доступа.")
        return

    body = m.text.split(maxsplit=1)
    if len(body) < 2:
        await m.answer("Формат: /note_add <book_id> [<страница>] ;; <текст>")
        return
    left, _, text = body[1].partition(";;")
    if not _:
        await m.answer("Нужен разделитель ';;' между параметрами и текстом.")
        return
    left = left.strip()
    text = text.strip()
    parts = left.split()
    if len(parts) < 1 or not parts[0].isdigit():
        await m.answer("Формат: /note_add <book_id> [<страница>] ;; <текст>")
        return
    book_id = int(parts[0])
    page = parse_int_safe(parts[1]) if len(parts) > 1 else None

    with Session(engine) as ses:
        user = get_or_create_user(ses, m.from_user.id, m.from_user.full_name)
        r = ses.scalar(
            select(Reading)
            .where(Reading.user_id == user.id, Reading.book_id == book_id)
            .order_by(Reading.finished_at.is_not(None), Reading.id.desc())
        )
        if not r:
            await m.answer("Сначала начни чтение: /startread <book_id>.")
            return
        n = Note(reading_id=r.id, page=page, text=text)
        ses.add(n)
        ses.commit()
        await m.answer(f"Заметка добавлена: [{n.id}] страница {page if page else '—'}.")

@dp.message(Command("notes"))
async def cmd_notes(m: Message):
    try:
        ensure_access(m)
    except PermissionError:
        await m.answer("Нет доступа.")
        return

    args = m.text.split()
    if len(args) < 2 or not args[1].isdigit():
        await m.answer("Формат: /notes <book_id>")
        return
    book_id = int(args[1])

    with Session(engine) as ses:
        user = get_or_create_user(ses, m.from_user.id, m.from_user.full_name)
        r = ses.scalar(
            select(Reading)
            .where(Reading.user_id == user.id, Reading.book_id == book_id)
            .order_by(Reading.finished_at.is_not(None), Reading.id.desc())
        )
        if not r:
            await m.answer("Нет ни одной сессии чтения этой книги.")
            return
        notes = ses.scalars(select(Note).where(Note.reading_id == r.id).order_by(Note.created_at.asc())).all()
        if not notes:
            await m.answer("Заметок нет. Добавь через /note_add.")
            return
        out = [f"Заметки (reading_id={r.id}):"]
        for n in notes:
            p = f"p.{n.page}" if n.page is not None else "p.—"
            out.append(f"[{n.id}] {p}: {n.text}")
        await m.answer("\n".join(out))

@dp.message(Command("note_del"))
async def cmd_note_del(m: Message):
    try:
        ensure_access(m)
    except PermissionError:
        await m.answer("Нет доступа.")
        return

    args = m.text.split()
    if len(args) < 2 or not args[1].isdigit():
        await m.answer("Формат: /note_del <note_id>")
        return
    note_id = int(args[1])

    with Session(engine) as ses:
        n = ses.get(Note, note_id)
        if not n:
            await m.answer("Заметка не найдена.")
            return
        ses.delete(n)
        ses.commit()
        await m.answer("Заметка удалена.")

@dp.message(Command("review_add"))
async def cmd_review_add(m: Message):
    try:
        ensure_access(m)
    except PermissionError:
        await m.answer("Нет доступа.")
        return

    body = m.text.split(maxsplit=1)
    if len(body) < 2:
        await m.answer("Формат: /review_add <book_id> [<оценка 1-10>] ;; <текст>")
        return
    left, _, text = body[1].partition(";;")
    if not _:
        await m.answer("Нужен разделитель ';;'.")
        return
    parts = left.strip().split()
    if len(parts) < 1 or not parts[0].isdigit():
        await m.answer("Формат: /review_add <book_id> [<оценка>] ;; <текст>")
        return
    book_id = int(parts[0])
    rating = parse_int_safe(parts[1]) if len(parts) > 1 else None
    if rating is not None and not (1 <= rating <= 10):
        await m.answer("Оценка должна быть от 1 до 10.")
        return

    with Session(engine) as ses:
        user = get_or_create_user(ses, m.from_user.id, m.from_user.full_name)
        book = ses.get(Book, book_id)
        if not book:
            await m.answer("Книга не найдена.")
            return
        r = Review(user_id=user.id, book_id=book_id, rating=rating, text=text.strip())
        ses.add(r)
        ses.commit()
        await m.answer(f"Рецензия добавлена: [{r.id}] на «{book.title}».")

@dp.message(Command("reviews"))
async def cmd_reviews(m: Message):
    try:
        ensure_access(m)
    except PermissionError:
        await m.answer("Нет доступа.")
        return

    args = m.text.split()
    if len(args) < 2 or not args[1].isdigit():
        await m.answer("Формат: /reviews <book_id>")
        return
    book_id = int(args[1])

    with Session(engine) as ses:
        book = ses.get(Book, book_id)
        if not book:
            await m.answer("Книга не найдена.")
            return
        rows = ses.execute(
            select(Review, User.name)
            .join(User, User.id == Review.user_id)
            .where(Review.book_id == book_id)
            .order_by(Review.created_at.desc())
        ).all()
        if not rows:
            await m.answer("Рецензий нет.")
            return
        out = [f"Рецензии на «{book.title}»:"] 
        for rev, username in rows:
            rate = f" [{rev.rating}/10]" if rev.rating is not None else ""
            out.append(f"[{rev.id}] {username}{rate}: {rev.text}")
        await m.answer("\n".join(out))

@dp.message(Command("stats"))
async def cmd_stats(m: Message):
    try:
        ensure_access(m)
    except PermissionError:
        await m.answer("Нет доступа.")
        return

    with Session(engine) as ses:
        user = get_or_create_user(ses, m.from_user.id, m.from_user.full_name)
        rows = ses.execute(
            select(Book.title, Book.author, func.count(Reading.id))
            .join(Reading, Reading.book_id == Book.id)
            .where(Reading.user_id == user.id, Reading.finished_at.is_not(None))
            .group_by(Book.id)
            .order_by(func.count(Reading.id).desc(), Book.title.asc())
        ).all()

        total_finished = sum(c for _, _, c in rows) if rows else 0
        out = [f"Статистика для {user.name}:"]
        out.append(f"Законченных чтений: {total_finished}")
        if rows:
            out.append("По книгам:")
            for title, author, cnt in rows:
                out.append(f"• {title} — {author} (прочитано раз: {cnt})")
        await m.answer("\n".join(out))

# ===================== WEB SERVER FOR RENDER (keep-alive) =====================
from fastapi import FastAPI

app = FastAPI()

@app.get("/")
async def root():
    return {"ok": True, "service": "librarybot"}

@app.get("/healthz")
async def healthz():
    return {"status": "ok"}

@app.on_event("startup")
async def on_startup():
    # start bot polling in background
    bot = Bot(BOT_TOKEN)
    asyncio.create_task(dp.start_polling(bot))
