import os
import random
import logging
from pathlib import Path
from datetime import date, datetime


def _load_dotenv():
    env_path = Path(__file__).resolve().parent / ".env"
    if not env_path.exists():
        return
    for line in env_path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            key, val = line.split("=", 1)
            os.environ.setdefault(key.strip(), val.strip().strip('"').strip("'"))


_load_dotenv()
from sqlalchemy import create_engine, Column, Integer, String, Date, DateTime, ForeignKey, Text, BigInteger
from sqlalchemy.orm import declarative_base, sessionmaker, relationship
from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup
from telegram.ext import (
    Application, CommandHandler, CallbackQueryHandler,
    MessageHandler, filters, ContextTypes
)

# ---------- Настройки ----------
TOKEN = os.environ.get("BOT_TOKEN")
if not TOKEN:
    raise SystemExit("Задайте BOT_TOKEN в файле .env или в переменных окружения.")
DATABASE_URL = "sqlite:///college_bot.db"

GROUP_NAMES = os.environ.get(
    "GROUP_NAMES",
    "2-ИСиП-9-2024,ИС-101,ИС-102,ИС-103,ИС-104,ИС-105",
).split(",")
SUBJECTS = [
    "Математика", "Физика", "Программирование", "История",
    "Английский язык", "Физкультура", "Информатика", "Экономика"
]
TIME_SLOTS = ["8:30-10:00", "10:10-11:40", "12:00-13:30", "13:40-15:10", "15:20-16:50"]

EMOJI = {
    "schedule": "📅", "submit": "⬆️", "role": "👤", "group": "👥",
    "submissions": "📂", "help": "❓", "back": "🔙", "teacher": "👩‍🏫",
    "student": "🧑‍🎓", "deadline": "⏰", "success": "🎉", "warning": "⚠️", "error": "❌"
}

# ---------- База данных ----------
engine = create_engine(DATABASE_URL, echo=False)
SessionLocal = sessionmaker(bind=engine)
Base = declarative_base()

class Group(Base):
    __tablename__ = "groups"
    id = Column(Integer, primary_key=True)
    name = Column(String, unique=True)

class Schedule(Base):
    __tablename__ = "schedules"
    id = Column(Integer, primary_key=True)
    group_id = Column(Integer, ForeignKey("groups.id"))
    day_of_week = Column(Integer)
    subject = Column(String)
    time = Column(String)
    group = relationship("Group", backref="schedules")

class User(Base):
    __tablename__ = "users"
    user_id = Column(BigInteger, primary_key=True)
    username = Column(String)
    role = Column(String, default="student")
    group_id = Column(Integer, ForeignKey("groups.id"), nullable=True)
    group = relationship("Group")

class Assignment(Base):
    __tablename__ = "assignments"
    id = Column(Integer, primary_key=True)
    teacher_id = Column(BigInteger, ForeignKey("users.user_id"))
    group_id = Column(Integer, ForeignKey("groups.id"))
    subject = Column(String)
    description = Column(Text)
    due_date = Column(Date)
    created_at = Column(DateTime, default=datetime.utcnow)
    teacher = relationship("User", backref="assignments")
    group = relationship("Group")

class Submission(Base):
    __tablename__ = "submissions"
    id = Column(Integer, primary_key=True)
    assignment_id = Column(Integer, ForeignKey("assignments.id"))
    student_id = Column(BigInteger, ForeignKey("users.user_id"))
    content_text = Column(Text, nullable=True)
    file_id = Column(String, nullable=True)
    submitted_at = Column(DateTime, default=datetime.utcnow)
    assignment = relationship("Assignment", backref="submissions")
    student = relationship("User", backref="submissions")

# ---------- Вспомогательные функции ----------
def get_user(update: Update, db):
    uid = update.effective_user.id
    user = db.query(User).filter_by(user_id=uid).first()
    if not user:
        user = User(user_id=uid, username=update.effective_user.username)
        db.add(user)
        db.commit()
    return user

def get_user_group_name(user, db):
    if user.group_id:
        g = db.query(Group).filter_by(id=user.group_id).first()
        return g.name if g else None
    return None

def days_rus(day_num):
    return ["Пн", "Вт", "Ср", "Чт", "Пт"][day_num]

def get_main_menu(user_role):
    keyboard = [
        [InlineKeyboardButton(f"📅 Расписание", callback_data="menu_schedule"),
         InlineKeyboardButton(f"⬆️ Сдать ДЗ", callback_data="menu_submit")],
        [InlineKeyboardButton(f"📂 Мои работы", callback_data="menu_my_submissions"),
         InlineKeyboardButton(f"👤 Профиль", callback_data="menu_profile")],
    ]
    if user_role == "teacher":
        keyboard.append([InlineKeyboardButton(f"📝 Добавить задание", callback_data="menu_add_homework"),
                         InlineKeyboardButton(f"📂 Проверить работы", callback_data="menu_view_submissions")])
    keyboard.append([InlineKeyboardButton(f"❓ Помощь", callback_data="menu_help")])
    return InlineKeyboardMarkup(keyboard)

def get_profile_menu(user, group_name):
    role_emoji = EMOJI["teacher"] if user.role == "teacher" else EMOJI["student"]
    status = f"{role_emoji} Роль: {'Преподаватель' if user.role == 'teacher' else 'Студент'}"
    group_info = f"{EMOJI['group']} Группа: {group_name}" if group_name else f"{EMOJI['warning']} Группа не выбрана"
    text = f"**Ваш профиль**\n\n{status}\n{group_info}\n\nВыберите действие:"
    keyboard = [
        [InlineKeyboardButton(f"👥 Сменить группу", callback_data="profile_change_group")],
        [InlineKeyboardButton(f"👤 Сменить роль", callback_data="profile_change_role")],
        [InlineKeyboardButton(f"🔙 Назад", callback_data="menu_back")]
    ]
    return text, InlineKeyboardMarkup(keyboard)

def get_group_selection_keyboard():
    db = SessionLocal()
    groups = db.query(Group).all()
    keyboard = []
    row = []
    for g in groups:
        row.append(InlineKeyboardButton(g.name, callback_data=f"setgroup_{g.id}"))
        if len(row) == 2:
            keyboard.append(row)
            row = []
    if row:
        keyboard.append(row)
    keyboard.append([InlineKeyboardButton(f"{EMOJI['back']} Назад", callback_data="menu_back")])
    db.close()
    return InlineKeyboardMarkup(keyboard)

def get_subject_keyboard(prefix, back_callback="menu_back"):
    keyboard = []
    row = []
    for s in SUBJECTS:
        row.append(InlineKeyboardButton(s, callback_data=f"{prefix}_{s}"))
        if len(row) == 2:
            keyboard.append(row)
            row = []
    if row:
        keyboard.append(row)
    keyboard.append([InlineKeyboardButton(f"{EMOJI['back']} Назад", callback_data=back_callback)])
    return InlineKeyboardMarkup(keyboard)

def create_random_schedule():
    db = SessionLocal()
    if db.query(Group).count() > 0:
        db.close()
        return
    for gname in GROUP_NAMES:
        group = Group(name=gname)
        db.add(group)
        db.flush()
        for day in range(5):
            for _ in range(random.randint(2, 4)):
                subj = random.choice(SUBJECTS)
                time = random.choice(TIME_SLOTS)
                db.add(Schedule(group_id=group.id, day_of_week=day, subject=subj, time=time))
    db.commit()
    db.close()
    logging.info("Расписание создано.")

async def show_main_menu(update: Update, context: ContextTypes.DEFAULT_TYPE):
    db = SessionLocal()
    user = get_user(update, db)
    group_name = get_user_group_name(user, db)
    role_emoji = EMOJI["teacher"] if user.role == "teacher" else EMOJI["student"]
    text = (
        f"🎓 *Главное меню*\n\n"
        f"{role_emoji} Роль: _{'Преподаватель' if user.role == 'teacher' else 'Студент'}_\n"
        f"{EMOJI['group']} Группа: _{group_name or 'не выбрана'}_\n\n"
        f"Выберите действие:"
    )
    if update.callback_query:
        await update.callback_query.edit_message_text(text, reply_markup=get_main_menu(user.role), parse_mode='Markdown')
    else:
        await update.message.reply_text(text, reply_markup=get_main_menu(user.role), parse_mode='Markdown')
    db.close()

# ---------- Обработчики ----------
async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await show_main_menu(update, context)

async def menu_back(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    await show_main_menu(update, context)

async def menu_schedule(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    db = SessionLocal()
    user = get_user(update, db)
    if not user.group:
        await query.edit_message_text(f"{EMOJI['warning']} Сначала выберите группу в Профиле.",
                                      reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton(f"{EMOJI['back']} Назад", callback_data="menu_back")]]))
        db.close(); return
    today = date.today().weekday()
    if today >= 5:
        await query.edit_message_text("😴 Сегодня выходной.", reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton(f"{EMOJI['back']} Назад", callback_data="menu_back")]]))
        db.close(); return
    lessons = db.query(Schedule).filter_by(group_id=user.group_id, day_of_week=today).order_by(Schedule.time).all()
    if not lessons:
        await query.edit_message_text("🎉 На сегодня пар нет.", reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton(f"{EMOJI['back']} Назад", callback_data="menu_back")]]))
        db.close(); return
    text = f"📅 *Расписание на {days_rus(today)}*\n\n"
    for l in lessons:
        text += f"🕐 {l.time}\n📖 {l.subject}\n\n"
    await query.edit_message_text(text, reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton(f"{EMOJI['back']} Назад", callback_data="menu_back")]]), parse_mode='Markdown')
    db.close()

async def menu_profile(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    db = SessionLocal()
    user = get_user(update, db)
    group_name = get_user_group_name(user, db)
    text, markup = get_profile_menu(user, group_name)
    await query.edit_message_text(text, reply_markup=markup, parse_mode='Markdown')
    db.close()

async def profile_change_group(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    await query.edit_message_text("👥 *Выберите группу:*", reply_markup=get_group_selection_keyboard(), parse_mode='Markdown')

async def setgroup_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    db = SessionLocal()
    user = get_user(update, db)
    gid = int(query.data.split("_")[1])
    group = db.query(Group).filter_by(id=gid).first()
    if group:
        user.group_id = group.id
        user.role = "student"
        db.commit()
        await query.edit_message_text(f"{EMOJI['success']} Вы в группе *{group.name}* (студент).", reply_markup=get_main_menu(user.role), parse_mode='Markdown')
    else:
        await query.edit_message_text(f"{EMOJI['error']} Группа не найдена.", reply_markup=get_main_menu(user.role))
    db.close()

async def profile_change_role(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    keyboard = [
        [InlineKeyboardButton("🧑‍🎓 Студент", callback_data="setrole_student"),
         InlineKeyboardButton("👩‍🏫 Преподаватель", callback_data="setrole_teacher")],
        [InlineKeyboardButton(f"{EMOJI['back']} Назад", callback_data="menu_profile")]
    ]
    await query.edit_message_text("👤 *Выберите роль:*", reply_markup=InlineKeyboardMarkup(keyboard), parse_mode='Markdown')

async def setrole_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    db = SessionLocal()
    user = get_user(update, db)
    role = query.data.split("_")[1]
    user.role = role
    db.commit()
    group_name = get_user_group_name(user, db)
    text, markup = get_profile_menu(user, group_name)
    await query.edit_message_text(f"{EMOJI['success']} Роль изменена.\n\n" + text, reply_markup=markup, parse_mode='Markdown')
    db.close()

async def menu_my_submissions(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    db = SessionLocal()
    user = get_user(update, db)
    subs = db.query(Submission).filter_by(student_id=user.user_id).order_by(Submission.submitted_at.desc()).limit(10).all()
    if not subs:
        text = "📂 *У вас пока нет сданных работ.*"
    else:
        text = "📂 *Ваши последние сданные работы:*\n\n"
        for s in subs:
            text += f"📖 {s.assignment.subject}\n📅 Дедлайн: {s.assignment.due_date.strftime('%d.%m.%Y')}\n📤 Сдано: {s.submitted_at.strftime('%d.%m.%Y %H:%M')}\n\n"
    await query.edit_message_text(text, reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton(f"{EMOJI['back']} Назад", callback_data="menu_back")]]), parse_mode='Markdown')
    db.close()

async def menu_help(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    help_text = f"❓ *Помощь*\n\nВсе действия выполняются через кнопки меню.\nКоманда /start всегда возвращает в главное меню."
    await query.edit_message_text(help_text, reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton(f"{EMOJI['back']} Назад", callback_data="menu_back")]]), parse_mode='Markdown')

# ---------- Остальные обработчики ----------
async def menu_add_homework(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    db = SessionLocal()
    user = get_user(update, db)
    if user.role != "teacher":
        await query.edit_message_text(f"{EMOJI['warning']} Только для преподавателя.",
                                      reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton(f"{EMOJI['back']} Назад", callback_data="menu_back")]]))
        db.close(); return
    groups = db.query(Group).all()
    keyboard = [[InlineKeyboardButton(g.name, callback_data=f"hwgroup_{g.id}")] for g in groups]
    keyboard.append([InlineKeyboardButton(f"{EMOJI['back']} Назад", callback_data="menu_back")])
    await query.edit_message_text("👥 *Выберите группу:*", reply_markup=InlineKeyboardMarkup(keyboard), parse_mode='Markdown')
    db.close()

async def hw_group_chosen(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    gid = int(query.data.split("_")[1])
    context.user_data["hw_group_id"] = gid
    await query.edit_message_text("📖 *Выберите предмет:*", reply_markup=get_subject_keyboard("hwsubj"), parse_mode='Markdown')

async def hw_subject_chosen(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    s = query.data.split("_")[1]
    context.user_data["hw_subject"] = s
    context.user_data["awaiting_hw_desc"] = True
    await query.edit_message_text("📝 *Введите описание задания одним сообщением:*", parse_mode='Markdown')

async def hw_desc_received(update: Update, context: ContextTypes.DEFAULT_TYPE):
    context.user_data["hw_desc"] = update.message.text
    context.user_data["awaiting_hw_desc"] = False
    context.user_data["awaiting_hw_due"] = True
    await update.message.reply_text("📅 *Введите дату сдачи (ДД.ММ.ГГГГ):*", parse_mode='Markdown')

async def hw_due_received(update: Update, context: ContextTypes.DEFAULT_TYPE):
    try:
        due = datetime.strptime(update.message.text, "%d.%m.%Y").date()
    except ValueError:
        await update.message.reply_text(f"{EMOJI['error']} Неверный формат. Повторите ДД.ММ.ГГГГ:")
        return
    db = SessionLocal()
    user = get_user(update, db)
    assignment = Assignment(
        teacher_id=user.user_id,
        group_id=context.user_data["hw_group_id"],
        subject=context.user_data["hw_subject"],
        description=context.user_data["hw_desc"],
        due_date=due
    )
    db.add(assignment)
    db.commit()
    group = db.query(Group).filter_by(id=context.user_data["hw_group_id"]).first()
    await update.message.reply_text(
        f"{EMOJI['success']} Задание добавлено!\n"
        f"📖 {context.user_data['hw_subject']}\n👥 Группа: {group.name}\n📅 Срок: {due.strftime('%d.%m.%Y')}",
        reply_markup=get_main_menu(user.role)
    )
    context.user_data["awaiting_hw_due"] = False
    db.close()

async def menu_submit(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    db = SessionLocal()
    user = get_user(update, db)
    if not user.group:
        await query.edit_message_text(f"{EMOJI['warning']} Сначала выберите группу.",
                                      reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton(f"{EMOJI['back']} Назад", callback_data="menu_back")]]))
        db.close(); return
    today = date.today()
    assignments = db.query(Assignment).filter(Assignment.group_id==user.group_id, Assignment.due_date>=today).all()
    if not assignments:
        await query.edit_message_text("📭 Нет активных заданий.", reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton(f"{EMOJI['back']} Назад", callback_data="menu_back")]]))
        db.close(); return
    keyboard = [[InlineKeyboardButton(f"📖 {a.subject} | ⏰ {a.due_date.strftime('%d.%m')}", callback_data=f"submit_{a.id}")] for a in assignments]
    keyboard.append([InlineKeyboardButton(f"{EMOJI['back']} Назад", callback_data="menu_back")])
    await query.edit_message_text("⬆️ *Выберите задание для сдачи:*", reply_markup=InlineKeyboardMarkup(keyboard), parse_mode='Markdown')
    db.close()

async def submit_chosen(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    aid = int(query.data.split("_")[1])
    context.user_data["submit_aid"] = aid
    await query.edit_message_text("📎 *Отправьте вашу работу (текст, файл, фото).* Для завершения нажмите /done.", parse_mode='Markdown')

async def submit_receive(update: Update, context: ContextTypes.DEFAULT_TYPE):
    aid = context.user_data.get("submit_aid")
    if not aid:
        return
    db = SessionLocal()
    user = get_user(update, db)
    sub = Submission(assignment_id=aid, student_id=user.user_id)
    if update.message.text:
        sub.content_text = update.message.text
    if update.message.document:
        sub.file_id = update.message.document.file_id
    elif update.message.photo:
        sub.file_id = update.message.photo[-1].file_id
    db.add(sub)
    db.commit()
    await update.message.reply_text(f"{EMOJI['success']} Работа принята! Можете отправить ещё или нажмите /done.")
    db.close()

async def submit_done(update: Update, context: ContextTypes.DEFAULT_TYPE):
    context.user_data.pop("submit_aid", None)
    await update.message.reply_text(f"{EMOJI['success']} Сдача завершена.", reply_markup=get_main_menu("student"))

async def menu_view_submissions(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    db = SessionLocal()
    user = get_user(update, db)
    if user.role != "teacher":
        await query.edit_message_text(f"{EMOJI['warning']} Только для преподавателя.",
                                      reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton(f"{EMOJI['back']} Назад", callback_data="menu_back")]]))
        db.close(); return
    assignments = db.query(Assignment).filter_by(teacher_id=user.user_id).all()
    if not assignments:
        await query.edit_message_text("📭 У вас пока нет заданий.", reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton(f"{EMOJI['back']} Назад", callback_data="menu_back")]]))
        db.close(); return
    keyboard = [[InlineKeyboardButton(f"📖 {a.subject} ({a.group.name}) | 📅 {a.due_date.strftime('%d.%m')}", callback_data=f"viewsub_{a.id}")] for a in assignments]
    keyboard.append([InlineKeyboardButton(f"{EMOJI['back']} Назад", callback_data="menu_back")])
    await query.edit_message_text("📂 *Выберите задание для проверки:*", reply_markup=InlineKeyboardMarkup(keyboard), parse_mode='Markdown')
    db.close()

async def view_submissions_show(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    aid = int(query.data.split("_")[1])
    db = SessionLocal()
    subs = db.query(Submission).filter_by(assignment_id=aid).all()
    if not subs:
        await query.edit_message_text("📭 Нет сданных работ.", reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton(f"{EMOJI['back']} Назад", callback_data="menu_back")]]))
        db.close(); return
    text = f"📂 *Работы по заданию ID{aid}:*\n\n"
    for s in subs:
        student = db.query(User).filter_by(user_id=s.student_id).first()
        name = f"@{student.username}" if student and student.username else f"ID{student.user_id}"
        text += f"👤 {name}\n"
        if s.content_text:
            text += f"📝 {s.content_text[:100]}\n"
        text += f"📅 Сдано: {s.submitted_at.strftime('%d.%m.%Y %H:%M')}\n\n"
    await query.edit_message_text(text, reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton(f"{EMOJI['back']} Назад", callback_data="menu_back")]]), parse_mode='Markdown')
    db.close()

async def echo(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if context.user_data.get("awaiting_hw_desc"):
        await hw_desc_received(update, context)
    elif context.user_data.get("awaiting_hw_due"):
        await hw_due_received(update, context)
    else:
        await update.message.reply_text("Используйте меню или команду /start.")

# ---------- Запуск ----------
def main():
    logging.basicConfig(level=logging.INFO)
    Base.metadata.create_all(engine)
    create_random_schedule()

    application = Application.builder().token(TOKEN).build()
    application.add_handler(CommandHandler("start", start))
    application.add_handler(CommandHandler("done", submit_done))
    application.add_handler(CallbackQueryHandler(menu_back, pattern="^menu_back$"))
    application.add_handler(CallbackQueryHandler(menu_schedule, pattern="^menu_schedule$"))
    application.add_handler(CallbackQueryHandler(menu_profile, pattern="^menu_profile$"))
    application.add_handler(CallbackQueryHandler(profile_change_group, pattern="^profile_change_group$"))
    application.add_handler(CallbackQueryHandler(profile_change_role, pattern="^profile_change_role$"))
    application.add_handler(CallbackQueryHandler(menu_my_submissions, pattern="^menu_my_submissions$"))
    application.add_handler(CallbackQueryHandler(menu_help, pattern="^menu_help$"))
    application.add_handler(CallbackQueryHandler(menu_add_homework, pattern="^menu_add_homework$"))
    application.add_handler(CallbackQueryHandler(hw_group_chosen, pattern="^hwgroup_"))
    application.add_handler(CallbackQueryHandler(hw_subject_chosen, pattern="^hwsubj_"))
    application.add_handler(CallbackQueryHandler(menu_submit, pattern="^menu_submit$"))
    application.add_handler(CallbackQueryHandler(submit_chosen, pattern="^submit_"))
    application.add_handler(CallbackQueryHandler(menu_view_submissions, pattern="^menu_view_submissions$"))
    application.add_handler(CallbackQueryHandler(view_submissions_show, pattern="^viewsub_"))
    application.add_handler(CallbackQueryHandler(setgroup_callback, pattern="^setgroup_"))
    application.add_handler(CallbackQueryHandler(setrole_callback, pattern="^setrole_"))
    application.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, echo))
    application.add_handler(MessageHandler(filters.Document.ALL | filters.PHOTO, submit_receive))

    print("Бот запущен и работает. Для остановки нажмите Ctrl+C.")
    application.run_polling()

if __name__ == "__main__":
    main()