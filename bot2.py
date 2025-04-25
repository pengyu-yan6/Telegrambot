import logging
import os
import re
import json
from dotenv import load_dotenv
from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup
from telegram.ext import (
    Application,
    CommandHandler,
    MessageHandler,
    filters,
    ContextTypes,
    CallbackQueryHandler,
    ConversationHandler,
)
from telegram.constants import ChatType, ParseMode
from typing import Dict, List

# 加载 .env 文件
load_dotenv()

# 从环境变量获取 Token 和 Admin ID
BOT_TOKEN = os.getenv("BOT_TOKEN")
ADMIN_ID = int(os.getenv("ADMIN_ID"))  # Telegram ID 是数字

# 配置日志
# 配置日志
logging.basicConfig(
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s", level=logging.DEBUG  # <-- 改为 DEBUG
)
logger = logging.getLogger(__name__)

# 关键字和回复存储文件
KEYWORDS_FILE = "keywords.json"

# 对话状态
(
    SELECTING_ACTION,
    ASKING_KEYWORD,
    ASKING_REPLY,
    SELECTING_KEYWORD_TO_DELETE,
) = range(4)


# --- 数据加载与保存 ---
def load_keywords() -> dict:
    """从 JSON 文件加载关键字和回复"""
    try:
        with open(KEYWORDS_FILE, "r", encoding="utf-8") as f:
            return json.load(f)
    except FileNotFoundError:
        return {}
    except json.JSONDecodeError:
        logger.error(f"Error decoding {KEYWORDS_FILE}. Returning empty dict.")
        return {}


def save_keywords(keywords: dict):
    """将关键字和回复保存到 JSON 文件"""
    try:
        with open(KEYWORDS_FILE, "w", encoding="utf-8") as f:
            json.dump(keywords, f, ensure_ascii=False, indent=4)
    except IOError as e:
        logger.error(f"Error saving keywords to {KEYWORDS_FILE}: {e}")


# 加载初始关键字数据
keyword_responses = load_keywords()


# --- 辅助函数 ---
async def is_admin(update: Update, context: ContextTypes.DEFAULT_TYPE) -> bool:
    """检查用户是否是管理员"""
    user_id = update.effective_user.id
    if user_id == ADMIN_ID:
        return True
    else:
        await update.message.reply_text("抱歉，只有管理员才能执行此操作。")
        return False


# --- 命令处理 ---
async def start_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """处理 /start 命令，仅在私聊中响应"""
    if update.message.chat.type == ChatType.PRIVATE:
        user = update.effective_user
        welcome_text = (
            f"你好 {user.mention_markdown_v2()} 👋\n\n"
            "我是群组管理机器人。\n"
            "我可以帮助你自动回复群组中的特定关键字。\n\n"
            "如果你是管理员，可以使用 /settings 命令来配置我。\n\n"
            "要将我添加到群组，请在群组的“添加成员”选项中搜索我的用户名，然后将我添加进去。"
        )
        await update.message.reply_markdown_v2(welcome_text)
    # 在群组中忽略 /start 命令


async def settings_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    """处理 /settings 命令，启动设置对话 (仅限管理员私聊)"""
    if update.message.chat.type != ChatType.PRIVATE:
        await update.message.reply_text("请在与我的私聊中进行设置。")
        return ConversationHandler.END
    if update.effective_user.id != ADMIN_ID:
        await update.message.reply_text("抱歉，只有管理员才能访问设置。")
        return ConversationHandler.END

    keyboard = [
        [InlineKeyboardButton("➕ 添加关键字回复", callback_data="add_keyword")],
        [InlineKeyboardButton("🗑️ 删除关键字回复", callback_data="delete_keyword")],
        [InlineKeyboardButton("📄 查看所有关键字", callback_data="list_keywords")],
        [InlineKeyboardButton("⚙️ 管理服务消息", callback_data="manage_service_messages")],
        [InlineKeyboardButton("❓ 如何添加到群组", callback_data="how_to_add")],
        [InlineKeyboardButton("❌ 取消", callback_data="cancel_settings")],
    ]
    reply_markup = InlineKeyboardMarkup(keyboard)
    await update.message.reply_text("请选择你要执行的操作:", reply_markup=reply_markup)
    return SELECTING_ACTION


# --- 对话处理回调 ---
async def ask_keyword_prompt(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    """提示输入关键字"""
    query = update.callback_query
    await query.answer()
    await query.edit_message_text("请输入你要设置的关键字:")
    return ASKING_KEYWORD


async def ask_reply_prompt(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    """提示输入回复内容"""
    keyword = update.message.text.strip()
    if not keyword:
        await update.message.reply_text("关键字不能为空，请重新输入:")
        return ASKING_KEYWORD

    context.user_data["new_keyword"] = keyword
    await update.message.reply_text(f"好的，关键字是 '{keyword}'。\n现在请输入检测到此关键字时要自动回复的消息:")
    return ASKING_REPLY


async def save_keyword_reply(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    """保存新的关键字和回复"""
    reply = update.message.text.strip()
    if not reply:
        await update.message.reply_text("回复内容不能为空，请重新输入:")
        return ASKING_REPLY

    keyword = context.user_data.pop("new_keyword", None)
    if not keyword:
        await update.message.reply_text("发生错误，找不到关键字。请重新开始设置。")
        return await cancel_settings(update, context)

    # 处理关键词输入，分割、去重、排序
    keywords = []
    for kw in keyword.replace('，', ',').split(','):
        kw = kw.strip()
        if kw:
            keywords.append(kw)

    # 去重并排序（按长度降序）
    unique_keywords = sorted(list(set(keywords)), key=len, reverse=True)

    if not unique_keywords:
        await update.message.reply_text("错误：未输入有效关键词！")
        return ASKING_KEYWORD

    # 保存到关键词库
    keyword_entry = ",".join(unique_keywords)
    keyword_responses[keyword_entry] = reply
    save_keywords(keyword_responses)

    await update.message.reply_text(f"✅ 设置成功！\n关键字: '{keyword_entry}'\n回复: '{reply}'")
    return await show_settings_menu(update, context, text="请选择下一个操作:")


async def list_keywords(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    """列出现有的关键字和回复"""
    query = update.callback_query
    await query.answer()

    if not keyword_responses:
        await query.edit_message_text("当前没有设置任何关键字回复。")
    else:
        message_text = "当前设置的关键字和回复：\n\n"
        for i, (keyword, reply) in enumerate(keyword_responses.items(), 1):
            # 使用 Markdown V2 转义特殊字符
            escaped_keyword = keyword.replace('_', '\\_').replace('*', '\\*').replace('[', '\\[').replace(']',
                                                                                                          '\\]').replace(
                '(', '\\(').replace(')', '\\)').replace('~', '\\~').replace('`', '\\`').replace('>', '\\>').replace('#',
                                                                                                                    '\\#').replace(
                '+', '\\+').replace('-', '\\-').replace('=', '\\=').replace('|', '\\|').replace('{', '\\{').replace('}',
                                                                                                                    '\\}').replace(
                '.', '\\.').replace('!', '\\!')
            escaped_reply = reply.replace('_', '\\_').replace('*', '\\*').replace('[', '\\[').replace(']',
                                                                                                      '\\]').replace(
                '(', '\\(').replace(')', '\\)').replace('~', '\\~').replace('`', '\\`').replace('>', '\\>').replace('#',
                                                                                                                    '\\#').replace(
                '+', '\\+').replace('-', '\\-').replace('=', '\\=').replace('|', '\\|').replace('{', '\\{').replace('}',
                                                                                                                    '\\}').replace(
                '.', '\\.').replace('!', '\\!')
            message_text += f"{i}\\. *关键字*: `{escaped_keyword}`\n   *回复*: {escaped_reply}\n\n"

        # 重新显示设置菜单按钮
        keyboard = [
            [InlineKeyboardButton("➕ 添加关键字回复", callback_data="add_keyword")],
            [InlineKeyboardButton("🗑️ 删除关键字回复", callback_data="delete_keyword")],
            [InlineKeyboardButton("📄 查看所有关键字", callback_data="list_keywords")],
            [InlineKeyboardButton("❓ 如何添加到群组", callback_data="how_to_add")],
            [InlineKeyboardButton("❌ 返回", callback_data="back_to_main")],
        ]
        reply_markup = InlineKeyboardMarkup(keyboard)
        try:
            await query.edit_message_text(message_text, reply_markup=reply_markup, parse_mode=ParseMode.MARKDOWN_V2)
        except Exception as e:
            logger.error(f"Error sending list keywords: {e}")
            await query.edit_message_text(f"显示列表时出错: {e}\n\n{message_text[:3500]}...",
                                          reply_markup=reply_markup)  # 尝试发送截断的消息

    return SELECTING_ACTION  # 保持在选择操作状态


async def ask_keyword_to_delete(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    """显示要删除的关键字列表"""
    query = update.callback_query
    await query.answer()

    if not keyword_responses:
        await query.edit_message_text("没有可以删除的关键字。")
        # 返回主设置菜单
        return await show_settings_menu(update, context, edit_message=True, text="请选择操作:")

    keyboard = []
    for keyword in keyword_responses.keys():
        # Callback data 包含前缀以区分操作
        keyboard.append([InlineKeyboardButton(f"删除 '{keyword}'", callback_data=f"del_{keyword}")])
    keyboard.append([InlineKeyboardButton("🔙 返回", callback_data="back_to_main")])

    reply_markup = InlineKeyboardMarkup(keyboard)
    await query.edit_message_text("请选择要删除的关键字:", reply_markup=reply_markup)
    return SELECTING_KEYWORD_TO_DELETE


async def delete_keyword_confirm(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    """删除选定的关键字"""
    query = update.callback_query
    await query.answer()
    # 从 callback_data 中提取关键字 (去除 "del_" 前缀)
    keyword_to_delete = query.data[4:]

    if keyword_to_delete in keyword_responses:
        del keyword_responses[keyword_to_delete]
        save_keywords(keyword_responses)  # 保存更改
        await query.edit_message_text(f"✅ 关键字 '{keyword_to_delete}' 已删除。")
    else:
        await query.edit_message_text(f"❌ 错误：找不到关键字 '{keyword_to_delete}'。")

    # 返回主设置菜单
    return await show_settings_menu(update, context, text="请选择下一个操作:")


async def show_how_to_add(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    """显示如何将机器人添加到群组的说明"""
    query = update.callback_query
    await query.answer()
    how_to_add_text = (
        "💡 **如何将我添加到群组？**\n\n"
        "1. 打开你想要添加我的 Telegram 群组。\n"
        "2. 点击群组顶部的名称进入群组信息页面。\n"
        "3. 点击“添加成员”或类似的按钮。\n"
        f"4. 在搜索框中输入我的用户名：`@{context.bot.username}`\n"
        "5. 选择我并将我添加到群组。\n"
        "6. **重要**: 为了让我能够读取消息并自动回复，请确保在群组设置中给予我读取消息的权限（通常默认开启）。如果群组开启了隐私模式，我可能需要管理员权限才能读取所有消息。\n\n"
        "添加后，我就可以在群组中检测关键字并自动回复了！"
    )
    # 重新显示设置菜单按钮
    keyboard = [
        [InlineKeyboardButton("➕ 添加关键字回复", callback_data="add_keyword")],
        [InlineKeyboardButton("🗑️ 删除关键字回复", callback_data="delete_keyword")],
        [InlineKeyboardButton("📄 查看所有关键字", callback_data="list_keywords")],
        [InlineKeyboardButton("🔙 返回", callback_data="back_to_main")],
    ]
    reply_markup = InlineKeyboardMarkup(keyboard)
    await query.edit_message_text(how_to_add_text, reply_markup=reply_markup, parse_mode=ParseMode.MARKDOWN)
    return SELECTING_ACTION


async def show_settings_menu(update: Update, context: ContextTypes.DEFAULT_TYPE, text: str = "请选择你要执行的操作:",
                             edit_message: bool = True) -> int:
    """显示主设置菜单 (用于返回)"""
    keyboard = [
        [InlineKeyboardButton("➕ 添加关键字回复", callback_data="add_keyword")],
        [InlineKeyboardButton("🗑️ 删除关键字回复", callback_data="delete_keyword")],
        [InlineKeyboardButton("📄 查看所有关键字", callback_data="list_keywords")],
        [InlineKeyboardButton("❓ 如何添加到群组", callback_data="how_to_add")],
        [InlineKeyboardButton("❌ 取消", callback_data="cancel_settings")],
    ]
    reply_markup = InlineKeyboardMarkup(keyboard)

    # 根据调用来源决定是编辑消息还是发送新消息
    if edit_message and update.callback_query:
        try:
            await update.callback_query.edit_message_text(text, reply_markup=reply_markup)
        except Exception as e:  # 处理消息未修改等错误
            logger.warning(f"Error editing message to show settings menu: {e}")
            # 如果编辑失败，尝试发送新消息（可能因为消息内容相同）
            # await update.effective_message.reply_text(text, reply_markup=reply_markup)
    elif update.message:  # 如果是通过命令或文本消息触发
        await update.message.reply_text(text, reply_markup=reply_markup)
    elif update.effective_message:  # 备用方案，尝试使用 effective_message
        await update.effective_message.reply_text(text, reply_markup=reply_markup)

    return SELECTING_ACTION


async def cancel_settings(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    """取消设置对话"""
    query = update.callback_query
    if query:
        await query.answer()
        await query.edit_message_text("设置已取消。")
    elif update.message:
        await update.message.reply_text("设置已取消。")

    context.user_data.clear()  # 清除可能存在的临时数据
    return ConversationHandler.END


# --- 消息处理 ---
class KeywordMatcher:
    def __init__(self):
        self.keyword_map = {}
        self.compiled_patterns = []

    def load_keywords(self, keyword_entries):
        """中文优化版关键词加载"""
        self.keyword_map.clear()
        self.compiled_patterns = []

        # 提取所有关键词并排序（长→短）
        all_keywords = []
        for entry, reply in keyword_entries.items():
            for kw in re.split(r'[,，]', entry):
                if kw := kw.strip():
                    all_keywords.append((kw, reply))

        # 按长度降序+字典序排序
        all_keywords.sort(key=lambda x: (-len(x[0]), x[0]))

        # 构建中文友好的正则模式
        for kw, reply in all_keywords:
            # 中文专用边界检测：前面不能是中文/英文/数字，后面同理
            pattern = re.compile(
                rf'(?<![a-zA-Z0-9\u4e00-\u9fa5]){re.escape(kw)}(?![a-zA-Z0-9\u4e00-\u9fa5])',
                re.IGNORECASE
            )
            self.compiled_patterns.append((pattern, reply))
            self.keyword_map[kw.lower()] = reply

    def match(self, text):
        """执行匹配（返回首个匹配结果）"""
        text_lower = text.lower()
        for pattern, reply in self.compiled_patterns:
            if pattern.search(text_lower):
                # 二次验证确保不是子串（针对中文）
                match = pattern.search(text_lower)
                start, end = match.span()

                # 获取匹配的原文（保留大小写）
                matched_text = text[start:end]

                # 精确验证是否为独立词汇
                prev_valid = (start == 0) or not (
                            text[start - 1].isalpha() or text[start - 1].isdigit() or '\u4e00' <= text[
                        start - 1] <= '\u9fa5')
                next_valid = (end == len(text)) or not (
                            text[end].isalpha() or text[end].isdigit() or '\u4e00' <= text[end] <= '\u9fa5')

                if prev_valid and next_valid:
                    return reply
        return None


# 全局匹配器实例
keyword_matcher = KeywordMatcher()


async def handle_group_message(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not update.message or not update.message.text:
        return

    # 初始化匹配器（启动时或热更新时调用）
    if not keyword_matcher.keyword_map:
        try:
            with open(KEYWORDS_FILE, 'r', encoding='utf-8') as f:
                keyword_matcher.load_keywords(json.load(f))
                logger.debug("关键词库热加载完成")
        except Exception as e:
            logger.error(f"关键词加载失败: {e}")

    # 执行匹配
    matched_reply = keyword_matcher.match(update.message.text)

    if matched_reply:
        logger.info(f"精准命中: {update.message.text} → {matched_reply}")
        try:
            await update.message.reply_text(
                f"{update.message.from_user.mention_markdown_v2()} {matched_reply}",
                parse_mode=ParseMode.MARKDOWN_V2
            )
        except Exception as e:
            await update.message.reply_text(matched_reply)


async def handle_new_chat_members(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """处理机器人被添加到新群组的事件"""
    bot_username = context.bot.username
    for member in update.message.new_chat_members:
        if member.username == bot_username:
            chat_id = update.message.chat_id
            logger.info(f"Bot added to new group: {update.message.chat.title} ({chat_id})")
            welcome_message = (
                "大家好！我是关键字自动回复机器人。\n"
                f"管理员可以在与我的私聊中通过 /settings 命令来配置我。\n"
                f"我的私聊地址：@{bot_username}\n\n"
                "请确保我有关闭群组的隐私模式或拥有管理员权限，以便读取消息并进行回复。"
            )
            try:
                await context.bot.send_message(chat_id=chat_id, text=welcome_message)
            except Exception as e:
                logger.error(f"Failed to send welcome message to group {chat_id}: {e}")


# --- 主函数 ---
def main() -> None:
    """启动机器人"""
    if not BOT_TOKEN:
        logger.error("错误：未找到 BOT_TOKEN，请在 .env 文件中设置。")
        return
    if not ADMIN_ID:
        logger.error("错误：未找到 ADMIN_ID，请在 .env 文件中设置。")
        return

    application = Application.builder().token(BOT_TOKEN).build()

    # --- 对话处理器 ---
    settings_conv_handler = ConversationHandler(
        entry_points=[CommandHandler("settings", settings_command)],
        states={
            SELECTING_ACTION: [
                CallbackQueryHandler(ask_keyword_prompt, pattern="^add_keyword$"),
                CallbackQueryHandler(ask_keyword_to_delete, pattern="^delete_keyword$"),
                CallbackQueryHandler(list_keywords, pattern="^list_keywords$"),
                CallbackQueryHandler(show_how_to_add, pattern="^how_to_add$"),
                CallbackQueryHandler(show_settings_menu, pattern="^back_to_main$"),  # 返回主菜单
            ],
            ASKING_KEYWORD: [MessageHandler(filters.TEXT & ~filters.COMMAND, ask_reply_prompt)],
            ASKING_REPLY: [MessageHandler(filters.TEXT & ~filters.COMMAND, save_keyword_reply)],
            SELECTING_KEYWORD_TO_DELETE: [
                CallbackQueryHandler(delete_keyword_confirm, pattern="^del_.*$"),  # 匹配以 del_ 开头的回调
                CallbackQueryHandler(show_settings_menu, pattern="^back_to_main$"),  # 返回主菜单
            ],
        },
        fallbacks=[
            CallbackQueryHandler(cancel_settings, pattern="^cancel_settings$"),
            CommandHandler("cancel", cancel_settings)  # 允许用 /cancel 命令退出
        ],
        per_user=True,  # 每个用户的对话状态独立
        per_chat=True,  # 在私聊中进行
    )

    # --- 其他处理器 ---
    application.add_handler(CommandHandler("start", start_command))
    application.add_handler(settings_conv_handler)  # 添加设置对话处理器

    # --- !!! 修改这里 !!! ---
    # 使用更宽松的过滤器进行测试，捕获所有群组中的文本消息
    # 旧代码: application.add_handler(MessageHandler(filters.ChatType.GROUPS & filters.TEXT & ~filters.COMMAND, handle_group_message))
    application.add_handler(MessageHandler(filters.ChatType.GROUPS & filters.TEXT, handle_group_message))
    # --- !!! 修改结束 !!! ---

    application.add_handler(MessageHandler(filters.StatusUpdate.NEW_CHAT_MEMBERS, handle_new_chat_members))

    # 处理未知的回调查询（例如，旧的按钮消息）
    async def unknown_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
        query = update.callback_query
        await query.answer("这个按钮可能已经过期了。", show_alert=True)
        # 尝试删除或编辑消息，避免用户混淆
        try:
            await query.edit_message_text("操作已过期或取消。")
        except Exception:
            pass  # 忽略编辑错误

    application.add_handler(CallbackQueryHandler(unknown_callback))

    logger.info("机器人启动中...")
    application.run_polling()


if __name__ == "__main__":
    main()