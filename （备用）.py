# -*- coding: utf-8 -*-
import logging
import json
import os
import re
import platform
from decimal import Decimal, ROUND_HALF_UP, ROUND_DOWN, getcontext
from datetime import datetime, timedelta
from telegram import Update, ReplyKeyboardMarkup, KeyboardButton
from telegram.ext import (
    Application,
    CommandHandler,
    MessageHandler,
    filters,
    ContextTypes
)
from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.cron import CronTrigger
import pytz

# ==== 配置区 ====
AUTHOR_ID = 6925229367  # 👇替换为你的数字ID
BOT_TOKEN = "7669333124:AAEZnzU26OdydEgjpkn6IhzyJ-JXOAEqDgA"  # 👇替换为机器人Token
YOUR_CONTACT = "https://t.me/GT2026"  # 👇替换为你的联系方式
# ================

# ==== 系统配置 ====
TIMEZONE = "Asia/Shanghai"
DATA_FILE = "finance_data.json"
getcontext().rounding = ROUND_HALF_UP

# 跨平台时区设置
tz = pytz.timezone(TIMEZONE)
if platform.system() != 'Windows':
    import time

    os.environ['TZ'] = TIMEZONE
    time.tzset()
# ================

# ==== 日志配置 ====
logging.basicConfig(
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
    level=logging.INFO
)
logger = logging.getLogger(__name__)


# ================

# ==== 键盘布局 ====
def get_keyboard(chat_id=None):
    return ReplyKeyboardMarkup(
        keyboard=[
            [KeyboardButton("🆘 联系客服"), KeyboardButton("📊 实时账单")],
            [KeyboardButton("⚠️ 删除账单"), KeyboardButton("👤 操作人")],
            [KeyboardButton("/start")]
        ],
        resize_keyboard=True
    )


# ================

# ==== 正则表达式 ====
INCOME_PATTERN = r'^\+\d+\.?\d*(?:-\d+\.?\d*%?)?$'  # 匹配 +100 或 +100-5%
OUTCOME_PATTERN = r'^-\d+\.?\d*$'  # 匹配 -50
RATE_PATTERN = r'^汇率\s*(\d+\.?\d*)$'  # 匹配 汇率7.38
FEE_PATTERN = r'^费率\s*(\d+\.?\d*)$'  # 匹配 费率6
DURATION_PATTERN = r'^(\d+)([dh]?)$'  # 匹配时长格式 3d/12h/72


# ================

# ==== 数据管理 ====
def load_data():
    try:
        if not os.path.exists(DATA_FILE):
            return {}

        with open(DATA_FILE, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception as e:
        logger.error(f"数据加载失败: {str(e)}")
        return {}


def save_data(data):
    try:
        with open(DATA_FILE, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2, ensure_ascii=False)
    except Exception as e:
        logger.error(f"数据保存失败: {str(e)}")


group_data = load_data()


def get_group_data(chat_id):
    chat_str = str(chat_id)
    if chat_str not in group_data:
        group_data[chat_str] = {
            "exchange_rate": "7.38",
            "service_fee": "6.00",
            "current_transactions": [],
            "daily_initial": "0.00",
            "history": {},
            "operators": [str(AUTHOR_ID)],
            "temporary_grants": {}
        }
        save_data(group_data)
    return group_data[chat_str]


# ================

# ==== 权限检查 ====
def check_permission(chat_id, user_id):
    user_id_str = str(user_id)
    group = get_group_data(chat_id)

    # 检查是否是所有者
    if user_id == AUTHOR_ID:
        return True

    # 检查是否是永久操作员
    if user_id_str in group["operators"]:
        return True

    # 检查是否有有效的临时授权
    grants = group.get("temporary_grants", {})
    user_grant = grants.get(user_id_str)
    if user_grant:
        try:
            expires_at = datetime.fromisoformat(user_grant["expires_at"])
            return datetime.now(tz) < expires_at
        except:
            return False

    # 检查是否是来自所有者的临时授权
    owner_grants = group_data.get(str(AUTHOR_ID), {}).get("temporary_grants", {})
    owner_grant = owner_grants.get(user_id_str)
    if owner_grant:
        try:
            expires_at = datetime.fromisoformat(owner_grant["expires_at"])
            if datetime.now(tz) < expires_at:
                # 自动继承所有者的临时授权
                group["temporary_grants"][user_id_str] = owner_grant
                save_data(group_data)
                return True
        except:
            pass

    return False


# ================

# ==== 金额计算 ====
def safe_calculate(expr):
    allowed_chars = set("0123456789.+-*/% ")
    if not all(c in allowed_chars for c in expr):
        raise ValueError("非法字符")
    expr = expr.replace('%', '/100').replace(' ', '')
    try:
        return Decimal(expr).quantize(Decimal('0.00'))
    except:
        raise ValueError("无效计算")


# ================

# ==== 定时任务 ====
async def carry_over_task():
    now = datetime.now(tz)
    yesterday = now - timedelta(days=1)
    for chat_id in list(group_data.keys()):
        group = group_data[chat_id]
        income = sum(Decimal(t["actual"]) for t in group["current_transactions"] if t.get("type") == "入账")
        outcome = sum(Decimal(t["amount"]) for t in group["current_transactions"] if t.get("type") == "出账")
        carry_over = Decimal(group["daily_initial"]) + income - outcome

        group["history"][yesterday.strftime("%Y-%m-%d")] = {
            "transactions": group["current_transactions"].copy(),
            "carry_over": str(carry_over),
            "initial": group["daily_initial"]
        }

        three_days_ago = (now - timedelta(days=3)).strftime("%Y-%m-%d")
        group["history"] = {k: v for k, v in group["history"].items() if k >= three_days_ago}
        group["current_transactions"] = []
        group["daily_initial"] = str(carry_over)

        # 清理过期的临时授权
        grants = group.get("temporary_grants", {})
        expired_grants = [
            user_id for user_id, grant in grants.items()
            if datetime.fromisoformat(grant["expires_at"]) < now
        ]
        for user_id in expired_grants:
            del grants[user_id]

    save_data(group_data)
    logger.info("每日结转完成")


# ================

# ==== 群组管理 ====
async def on_new_chat_members(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """处理机器人被加入新群组的事件"""
    for member in update.message.new_chat_members:
        if member.id == context.bot.id:  # 如果是机器人自己被加入
            chat_id = update.effective_chat.id
            user_id = update.effective_user.id

            # 初始化群组数据
            group = get_group_data(chat_id)

            # 检查添加者是否有权限
            if not check_permission(chat_id, user_id):
                logger.warning(f"未授权用户 {user_id} 尝试将机器人添加到群组 {chat_id}")
                try:
                    await context.bot.send_message(
                        chat_id=chat_id,
                        text=f"⚠️ 您没有权限使用此机器人\n\n请联系管理员授权: {YOUR_CONTACT}",
                        reply_markup=get_keyboard(chat_id)
                    )
                    await context.bot.leave_chat(chat_id)
                    logger.info(f"已离开未授权群组 {chat_id}")
                except Exception as e:
                    logger.error(f"离开群组失败: {str(e)}")
                return

            # 如果是授权用户添加，确保临时授权被继承
            owner_grants = group_data.get(str(AUTHOR_ID), {}).get("temporary_grants", {})
            if str(user_id) in owner_grants:
                group["temporary_grants"][str(user_id)] = owner_grants[str(user_id)]
                save_data(group_data)

            await context.bot.send_message(
                chat_id=chat_id,
                text="✅ 财务机器人已激活！请使用 /start 查看使用说明",
                reply_markup=get_keyboard(chat_id))
            logger.info(f"已加入授权群组 {chat_id}，由用户 {user_id} 添加")


# ================

# ==== 授权管理 ====
async def add_temporary_access(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """添加临时授权"""
    try:
        if update.effective_chat.type != "private":
            await update.message.reply_text("⚠️ 此命令仅在私聊中可用",
                                            reply_markup=get_keyboard(update.effective_chat.id))
            return

        chat_id = update.effective_chat.id
        user_id = update.effective_user.id

        if user_id != AUTHOR_ID:
            await update.message.reply_text("❌ 只有机器人所有者可以授权临时访问",
                                            reply_markup=get_keyboard(chat_id))
            return

        args = context.args
        if len(args) < 1:
            await update.message.reply_text(
                "❌ 格式错误\n用法：/adda @用户名 <时长>\n"
                "示例：\n"
                "• /adda @user1 3d  # 3天\n"
                "• /adda @user2 12h # 12小时\n"
                "• /adda @user3 48   # 48小时(默认单位)",
                reply_markup=get_keyboard(chat_id))
            return

        target = args[0].strip()
        duration = "24h" if len(args) < 2 else args[1].lower()

        match = re.match(DURATION_PATTERN, duration)
        if not match:
            await update.message.reply_text(
                "❌ 时长格式错误\n"
                "正确格式：数字+单位（d=天，h=小时）\n"
                "示例：3d、12h、72（默认为小时）",
                reply_markup=get_keyboard(chat_id))
            return

        value = int(match.group(1))
        unit = match.group(2) or "h"

        if unit == "d":
            total_hours = value * 24
            if value > 99999:
                await update.message.reply_text("❌ 最大支持99999天授权",
                                                reply_markup=get_keyboard(chat_id))
                return
        else:
            total_hours = value
            if total_hours > 2399976:
                await update.message.reply_text("❌ 最大支持2399976小时授权",
                                                reply_markup=get_keyboard(chat_id))
                return

        try:
            if target.startswith('@'):
                user = await context.bot.get_chat(target)
                target_id = user.id
                target_name = f"@{user.username}" if user.username else user.full_name
            elif target.isdigit():
                target_id = int(target)
                try:
                    user = await context.bot.get_chat(target_id)
                    target_name = f"@{user.username}" if user.username else user.full_name
                except:
                    target_name = str(target_id)
            else:
                await update.message.reply_text("❌ 格式错误\n请输入用户ID或@用户名",
                                                reply_markup=get_keyboard(chat_id))
                return

            expires_at = (datetime.now(tz) + timedelta(hours=total_hours)).isoformat()

            # 添加到所有者数据
            owner_data = get_group_data(AUTHOR_ID)
            owner_data["temporary_grants"][str(target_id)] = {
                "granted_by": user_id,
                "granted_at": datetime.now(tz).isoformat(),
                "expires_at": expires_at,
                "duration": f"{value}{unit}",
                "total_hours": total_hours
            }

            # 添加到当前群组（如果是私聊）
            if chat_id > 0:
                group_data[str(chat_id)]["temporary_grants"][str(target_id)] = owner_data["temporary_grants"][
                    str(target_id)]

            save_data(group_data)

            time_desc = f"{value}{unit}"
            if unit == "d" or (unit == "h" and total_hours >= 24):
                days = total_hours // 24
                hours = total_hours % 24
                time_desc = f"{days}天{hours}小时" if hours else f"{days}天"

            await update.message.reply_text(
                f"✅ 已授权 {target_name} 临时使用权限 ({time_desc})\n"
                f"到期时间: {datetime.fromisoformat(expires_at).strftime('%Y-%m-%d %H:%M')}\n\n"
                f"该用户现在可以将机器人添加到群组中使用",
                reply_markup=get_keyboard(chat_id))
        except Exception as e:
            logger.error(f"用户解析失败: {str(e)}", exc_info=True)
            await update.message.reply_text(f"❌ 找不到用户: {target}",
                                            reply_markup=get_keyboard(chat_id))

    except Exception as e:
        logger.error(f"授权处理失败: {str(e)}", exc_info=True)
        await update.message.reply_text(f"❌ 处理授权时出错: {str(e)}",
                                        reply_markup=get_keyboard(chat_id))


async def remove_temporary_access(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """撤销临时授权"""
    try:
        if update.effective_chat.type != "private":
            await update.message.reply_text("⚠️ 此命令仅在私聊中可用",
                                            reply_markup=get_keyboard(update.effective_chat.id))
            return

        chat_id = update.effective_chat.id
        user_id = update.effective_user.id

        if user_id != AUTHOR_ID:
            await update.message.reply_text("❌ 只有机器人所有者可以撤销临时授权",
                                            reply_markup=get_keyboard(chat_id))
            return

        args = context.args
        if len(args) < 1:
            await update.message.reply_text(
                "❌ 格式错误\n用法：/subb @用户名 或 /subb 用户ID",
                reply_markup=get_keyboard(chat_id))
            return

        target = args[0].strip()

        try:
            if target.startswith('@'):
                user = await context.bot.get_chat(target)
                target_id = user.id
                target_name = f"@{user.username}" if user.username else user.full_name
            elif target.isdigit():
                target_id = int(target)
                try:
                    user = await context.bot.get_chat(target_id)
                    target_name = f"@{user.username}" if user.username else user.full_name
                except:
                    target_name = str(target_id)
            else:
                await update.message.reply_text("❌ 格式错误\n请输入用户ID或@用户名",
                                                reply_markup=get_keyboard(chat_id))
                return

            # 从所有群组中移除该用户的临时授权
            removed = False
            for chat_str, group in group_data.items():
                if str(target_id) in group.get("temporary_grants", {}):
                    del group["temporary_grants"][str(target_id)]
                    removed = True

            if removed:
                save_data(group_data)
                await update.message.reply_text(
                    f"✅ 已撤销 {target_name} 的所有临时使用权限",
                    reply_markup=get_keyboard(chat_id))
            else:
                await update.message.reply_text(
                    f"⚠️ {target_name} 没有临时使用权限",
                    reply_markup=get_keyboard(chat_id))
        except Exception as e:
            logger.error(f"撤销授权失败: {str(e)}", exc_info=True)
            await update.message.reply_text(f"❌ 撤销授权失败: {str(e)}",
                                            reply_markup=get_keyboard(chat_id))
    except Exception as e:
        logger.error(f"撤销授权处理失败: {str(e)}", exc_info=True)
        await update.message.reply_text(f"❌ 处理撤销授权时出错: {str(e)}",
                                        reply_markup=get_keyboard(chat_id))


async def list_grants(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """查看授权列表"""
    try:
        if update.effective_chat.type != "private":
            await update.message.reply_text("⚠️ 此命令仅在私聊中可用",
                                            reply_markup=get_keyboard(update.effective_chat.id))
            return

        chat_id = update.effective_chat.id
        user_id = update.effective_user.id

        if user_id != AUTHOR_ID:
            await update.message.reply_text("❌ 只有机器人所有者可以查看授权列表",
                                            reply_markup=get_keyboard(chat_id))
            return

        # 获取所有临时授权用户（从所有者数据）
        owner_data = get_group_data(AUTHOR_ID)
        grants = owner_data.get("temporary_grants", {})

        if not grants:
            await update.message.reply_text("ℹ️ 当前没有临时授权用户",
                                            reply_markup=get_keyboard(chat_id))
            return

        now = datetime.now(tz)
        grant_list = []

        for user_id_str, grant in grants.items():
            try:
                user = await context.bot.get_chat(int(user_id_str))
                display_name = f"@{user.username}" if user.username else user.full_name
                user_name = f"{display_name}"
            except:
                user_name = f"未知用户 (ID: {user_id_str})"

            expires_at = datetime.fromisoformat(grant["expires_at"])
            remaining = expires_at - now
            hours = max(0, round(remaining.total_seconds() / 3600, 1))

            grant_list.append(
                f"🔹 {user_name} (ID: {user_id_str})\n"
                f"   - 授权时长: {grant['duration']}\n"
                f"   - 剩余时间: {hours}小时\n"
                f"   - 到期时间: {expires_at.strftime('%Y-%m-%d %H:%M')}\n"
                f'═════════════════════\n'
            )

        await update.message.reply_text(
            "📋 临时授权用户列表:\n\n" + "\n".join(grant_list),
            reply_markup=get_keyboard(chat_id))
    except Exception as e:
        logger.error(f"列出授权失败: {str(e)}", exc_info=True)
        await update.message.reply_text(f"❌ 列出授权失败: {str(e)}",
                                        reply_markup=get_keyboard(chat_id))


# ================

# ==== 命令处理 ====
async def handle_start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user = update.effective_user
    chat_id = update.effective_chat.id

    if update.effective_chat.type == "private":
        welcome_msg = (
            f"👋 欢迎使用财务管理系统，{user.first_name}！\n"
            "+1000        入账 (示例)\n"
            "-500         出账 (示例)\n"
            "汇率7.38   设置汇率\n"
            "费率6        设置手续费\n\n"
            "【管理命令】\n"
            "/add @用户名  添加操作员\n"
            "/sub @用户名  移除操作员\n"
            "/adda @用户名 时长  临时授权\n"
            "   (例: /adda @user1 3d 或 /adda @user2 72h)\n"
            "/subb @用户名 撤销授权\n"
            "/ls 查看所有授权\n\n"
            "【快捷按钮】\n"
            "📊 实时账单 - 查看详细账单\n"
            "👤 操作人 - 查看管理员\n"
            "⚠️ 删除账单 - 清除所有数据\n\n"
            "【高级功能】\n"
            "发送带指令的图片（如描述写'+100'）\n"
            "【客服支持】\n"
            f"遇到问题请联系: {YOUR_CONTACT}"
        )
    else:
        welcome_msg = (
            f"👋 财务管理系统已就绪！\n"
            "【基本命令】\n"
            "+1000   入账\n"
            "-500    出账\n"
            "汇率7.38 设置汇率\n"
            "费率6    设置手续费\n\n"
            "【快捷按钮】\n"
            "📊 实时账单 - 查看详细账单\n"
            f"【客服支持】{YOUR_CONTACT}"
        )

    await update.message.reply_text(welcome_msg, reply_markup=get_keyboard(chat_id))


async def add_operator(update: Update, context: ContextTypes.DEFAULT_TYPE):
    try:
        chat_id = update.effective_chat.id
        user_id = update.effective_user.id

        if not check_permission(chat_id, user_id):
            await update.message.reply_text("❌ 您没有权限添加操作员", reply_markup=get_keyboard(chat_id))
            return

        args = context.args
        if len(args) != 1:
            await update.message.reply_text("❌ 格式错误\n用法：/add 用户ID 或 /add @用户名",
                                            reply_markup=get_keyboard(chat_id))
            return

        target = args[0].strip()
        group = get_group_data(chat_id)

        if target.startswith('@'):
            try:
                members = await context.bot.get_chat_administrators(chat_id)

                target_username = target[1:].lower()
                matched_member = None

                for member in members:
                    user = member.user
                    if user.username and user.username.lower() == target_username:
                        matched_member = user
                        break

                if not matched_member:
                    usernames = [f"@{m.user.username}" for m in members if m.user.username]
                    suggestion_msg = (
                        f"❌ 找不到用户 {target}\n\n"
                        f"当前群组管理员列表:\n"
                        f"{', '.join(usernames) if usernames else '无用户名用户'}\n\n"
                        "请检查用户名大小写是否正确"
                    )
                    await update.message.reply_text(suggestion_msg, reply_markup=get_keyboard(chat_id))
                    return

                target_id = matched_member.id
                target_name = f"@{matched_member.username}" if matched_member.username else matched_member.full_name

            except Exception as e:
                logger.error(f"获取群组成员失败: {str(e)}", exc_info=True)
                await update.message.reply_text(
                    "❌ 添加失败，请确保：\n"
                    "1. 机器人是群组管理员\n"
                    "2. 用户名正确（区分大小写）\n"
                    "3. 用户在当前群组中\n\n"
                    f"错误详情: {str(e)}",
                    reply_markup=get_keyboard(chat_id)
                )
                return
        elif target.isdigit():
            target_id = int(target)
            try:
                user = await context.bot.get_chat(target_id)
                target_name = f"@{user.username}" if user.username else user.full_name
            except:
                target_name = str(target_id)
        else:
            await update.message.reply_text("❌ 格式错误\n请输入用户ID（如12345）或用户名（如@abc）",
                                            reply_markup=get_keyboard(chat_id))
            return

        if str(target_id) not in group["operators"]:
            group["operators"].append(str(target_id))
            save_data(group_data)
            await update.message.reply_text(f"✅ 已添加操作员 {target_name}", reply_markup=get_keyboard(chat_id))
        else:
            await update.message.reply_text(f"⚠️ {target_name} 已是操作员", reply_markup=get_keyboard(chat_id))
    except Exception as e:
        logger.error(f"添加操作员失败: {str(e)}", exc_info=True)
        await update.message.reply_text(f"❌ 添加失败: {str(e)}", reply_markup=get_keyboard(chat_id))


async def remove_operator(update: Update, context: ContextTypes.DEFAULT_TYPE):
    try:
        chat_id = update.effective_chat.id
        user_id = update.effective_user.id

        if not check_permission(chat_id, user_id):
            await update.message.reply_text("❌ 您没有权限执行此操作", reply_markup=get_keyboard(chat_id))
            return

        args = context.args
        if len(args) != 1:
            await update.message.reply_text(
                "❌ 格式错误\n用法：/sub 用户ID 或 /sub @用户名\n"
                "注意：此命令仅移除当前群组的操作员权限，不影响其他权限",
                reply_markup=get_keyboard(chat_id))
            return

        target = args[0].strip()
        group = get_group_data(chat_id)
        operators = group["operators"]

        # 处理通过用户名移除的情况
        if target.startswith('@'):
            target_username = target[1:].lower()
            target_id = None

            # 检查当前群组的操作员列表
            for op_id in operators:
                try:
                    user = await context.bot.get_chat(int(op_id))
                    if user.username and user.username.lower() == target_username:
                        target_id = op_id
                        target_name = f"@{user.username}"
                        break
                except:
                    continue

            if not target_id:
                await update.message.reply_text(
                    f"❌ 在当前群组中找不到操作员 {target}\n"
                    f"提示：使用 /ls 查看所有授权用户",
                    reply_markup=get_keyboard(chat_id))
                return

        # 处理通过用户ID移除的情况
        elif target.isdigit():
            target_id = target
            try:
                user = await context.bot.get_chat(int(target_id))
                target_name = f"@{user.username}" if user.username else user.full_name
            except:
                target_name = str(target_id)
        else:
            await update.message.reply_text("❌ 格式错误\n请输入用户ID（如12345）或用户名（如@abc）",
                                            reply_markup=get_keyboard(chat_id))
            return

        # 验证目标用户是否在当前群组的操作员列表中
        if target_id in operators:
            if target_id == str(AUTHOR_ID):
                await update.message.reply_text("⚠️ 不能移除机器人所有者", reply_markup=get_keyboard(chat_id))
                return

            # 仅从当前群组的操作员列表中移除（不影响授权权限）
            group["operators"].remove(target_id)
            save_data(group_data)

            # 获取用户当前权限状态
            permission_status = []
            if check_permission(chat_id, int(target_id)):
                permission_status.append("仍有其他权限（如临时授权）")

            response = (
                f"✅ 已从当前群组移除操作员 {target_name}\n"
                f"{'⚠️ ' + ', '.join(permission_status) if permission_status else ''}"
            )
            await update.message.reply_text(response, reply_markup=get_keyboard(chat_id))
        else:
            await update.message.reply_text(
                f"⚠️ {target_name if 'target_name' in locals() else target_id} 不是当前群组的操作员\n"
                f"提示：使用 /ls 查看所有授权用户",
                reply_markup=get_keyboard(chat_id))
    except Exception as e:
        logger.error(f"移除操作员失败: {str(e)}", exc_info=True)
        await update.message.reply_text(f"❌ 移除失败: {str(e)}", reply_markup=get_keyboard(chat_id))


async def handle_income(update: Update, context: ContextTypes.DEFAULT_TYPE):
    try:
        chat_id = update.effective_chat.id
        user_id = update.effective_user.id

        if not check_permission(chat_id, user_id):
            await update.message.reply_text("❌ 您没有权限执行此操作", reply_markup=get_keyboard(chat_id))
            return

        text = update.message.text
        group = get_group_data(chat_id)
        time_str = datetime.now(tz).strftime("%Y/%m/%d %H:%M")

        parts = text[1:].split('-')
        raw_amount = safe_calculate(parts[0])
        fee_percent = Decimal(group["service_fee"])

        if len(parts) > 1:
            fee_str = parts[1].replace('%', '').strip()
            fee_percent = safe_calculate(fee_str).quantize(Decimal('0.00'))

        fee_amount = (raw_amount * fee_percent / 100).quantize(Decimal('0.00'), rounding=ROUND_DOWN)
        actual_amount = (raw_amount - fee_amount).quantize(Decimal('0.00'))

        transaction_data = {
            "time": time_str,
            "type": "入账",
            "raw": str(raw_amount),
            "actual": str(actual_amount),
            "fee": str(fee_percent),
            "original_msg_id": update.message.message_id
        }
        group["current_transactions"].append(transaction_data)
        save_data(group_data)

        response = (
            f"✅入账成功\n"
            f"{generate_detailed_bill(chat_id)}"
        )
        await update.message.reply_text(response, parse_mode='HTML', reply_markup=get_keyboard(chat_id))
    except Exception as e:
        await update.message.reply_text(f"❌ 入账失败：{str(e)}", reply_markup=get_keyboard(chat_id))


async def handle_outcome(update: Update, context: ContextTypes.DEFAULT_TYPE):
    try:
        chat_id = update.effective_chat.id
        user_id = update.effective_user.id

        if not check_permission(chat_id, user_id):
            await update.message.reply_text("❌ 您没有权限执行此操作", reply_markup=get_keyboard(chat_id))
            return

        text = update.message.text
        group = get_group_data(chat_id)
        amount = safe_calculate(text[1:])

        current_balance = Decimal(group["daily_initial"]) + sum(
            Decimal(t["actual"]) for t in group["current_transactions"] if t.get("type") == "入账"
        ) - sum(Decimal(t["amount"]) for t in group["current_transactions"] if t.get("type") == "出账")

        if amount > current_balance:
            await update.message.reply_text(
                f"❌ 出账失败：余额不足（可用：{current_balance:.2f}元）",
                reply_markup=get_keyboard(chat_id)
            )
            return

        group["current_transactions"].append({
            "time": datetime.now(tz).strftime("%Y/%m/%d %H:%M"),
            "type": "出账",
            "amount": str(amount),
            "original_msg_id": update.message.message_id
        })
        save_data(group_data)

        response = (
            f"✅ 出账成功\n"
            f"{generate_detailed_bill(chat_id)}"
        )
        await update.message.reply_text(response, parse_mode='HTML', reply_markup=get_keyboard(chat_id))
    except Exception as e:
        await update.message.reply_text(f"❌ 出账失败：{str(e)}", reply_markup=get_keyboard(chat_id))


async def handle_rate_setting(update: Update, context: ContextTypes.DEFAULT_TYPE):
    try:
        chat_id = update.effective_chat.id
        user_id = update.effective_user.id

        if not check_permission(chat_id, user_id):
            await update.message.reply_text("❌ 您没有权限执行此操作", reply_markup=get_keyboard(chat_id))
            return

        text = update.message.text
        group = get_group_data(chat_id)
        match = re.match(RATE_PATTERN, text)
        new_rate = safe_calculate(match.group(1)).quantize(Decimal('0.00'))

        group["exchange_rate"] = str(new_rate if new_rate > 0 else Decimal('0'))
        save_data(group_data)

        response = (
            f"✅ 汇率已设置为 {new_rate:.2f}\n\n"
            f"{generate_detailed_bill(chat_id)}"
        )
        await update.message.reply_text(response, parse_mode='HTML', reply_markup=get_keyboard(chat_id))
    except Exception as e:
        await update.message.reply_text(f"❌ 汇率设置失败：{str(e)}", reply_markup=get_keyboard(chat_id))


async def handle_fee_setting(update: Update, context: ContextTypes.DEFAULT_TYPE):
    try:
        chat_id = update.effective_chat.id
        user_id = update.effective_user.id

        if not check_permission(chat_id, user_id):
            await update.message.reply_text("❌ 您没有权限执行此操作", reply_markup=get_keyboard(chat_id))
            return

        text = update.message.text
        group = get_group_data(chat_id)
        match = re.match(FEE_PATTERN, text)
        new_fee = safe_calculate(match.group(1)).quantize(Decimal('0.00'))

        group["service_fee"] = str(new_fee)
        save_data(group_data)

        response = (
            f"✅ 手续费已设置为 {new_fee:.2f}%\n\n"
            f"{generate_detailed_bill(chat_id)}"
        )
        await update.message.reply_text(response, parse_mode='HTML', reply_markup=get_keyboard(chat_id))
    except Exception as e:
        await update.message.reply_text(f"❌ 手续费设置失败：{str(e)}", reply_markup=get_keyboard(chat_id))


async def delete_all(update: Update, context: ContextTypes.DEFAULT_TYPE):
    try:
        chat_id = update.effective_chat.id
        user_id = update.effective_user.id

        if not check_permission(chat_id, user_id):
            await update.message.reply_text("❌ 您没有权限执行此操作", reply_markup=get_keyboard(chat_id))
            return

        group = get_group_data(chat_id)
        group["current_transactions"] = []
        group["daily_initial"] = "0.00"
        save_data(group_data)

        await update.message.reply_text(
            "✅ 所有数据已清除\n\n" + generate_detailed_bill(chat_id),
            reply_markup=get_keyboard(chat_id),
            parse_mode='HTML'
        )
    except Exception as e:
        await update.message.reply_text(f"❌ 删除失败：{str(e)}", reply_markup=get_keyboard(chat_id))


async def handle_show_bill(update: Update, context: ContextTypes.DEFAULT_TYPE):
    try:
        chat_id = update.effective_chat.id
        user_id = update.effective_user.id

        if not check_permission(chat_id, user_id):
            await update.message.reply_text("❌ 您没有权限执行此操作", reply_markup=get_keyboard(chat_id))
            return

        bill_text = generate_detailed_bill(chat_id)
        await update.message.reply_text(
            bill_text,
            parse_mode='HTML',
            reply_markup=get_keyboard(chat_id))
    except Exception as e:
        await update.message.reply_text(f"❌ 获取账单失败: {str(e)}", reply_markup=get_keyboard(chat_id))


async def handle_show_operators(update: Update, context: ContextTypes.DEFAULT_TYPE):
    try:
        chat_id = update.effective_chat.id
        user_id = update.effective_user.id

        if not check_permission(chat_id, user_id):
            await update.message.reply_text("❌ 您没有权限执行此操作", reply_markup=get_keyboard(chat_id))
            return

        group = get_group_data(chat_id)
        operators = []
        for uid in group["operators"]:
            try:
                user = await context.bot.get_chat(int(uid))
                operators.append(f"🔹 {user.full_name} (ID: {uid})")
            except:
                operators.append(f"🔹 未知用户 (ID: {uid})")

        # 添加临时授权用户
        grants = group.get("temporary_grants", {})
        for uid_str, grant in grants.items():
            try:
                user = await context.bot.get_chat(int(uid_str))
                expires_at = datetime.fromisoformat(grant["expires_at"])
                remaining = expires_at - datetime.now(tz)
                hours = max(0, round(remaining.total_seconds() / 3600, 1))
                operators.append(
                    f"🔸 {user.full_name}(ID: {uid_str})\n"
                )
            except:
                operators.append(f"🔸 未知用户 (ID: {uid_str}) [临时授权]")

        await update.message.reply_text(
            "<b>👥 当前操作员：</b>\n\n" + "\n".join(operators),
            reply_markup=get_keyboard(chat_id),
            parse_mode='HTML'
        )
    except Exception as e:
        await update.message.reply_text("❌ 获取信息失败", reply_markup=get_keyboard(chat_id))


def generate_detailed_bill(chat_id):
    try:
        group = get_group_data(chat_id)
        exchange_rate = Decimal(group["exchange_rate"])
        service_fee = Decimal(group["service_fee"])
        transactions = group["current_transactions"]

        income = [t for t in transactions if t.get("type") == "入账"]
        outcome = [t for t in transactions if t.get("type") == "出账"]

        total_income = sum(Decimal(t.get("actual", "0")) for t in income)
        total_outcome = sum(Decimal(t.get("amount", "0")) for t in outcome)
        remaining_cny = (Decimal(group["daily_initial"]) + total_income - total_outcome).quantize(Decimal('0.00'))

        rate_display = f"{exchange_rate:.2f}" if exchange_rate > 0 else "未设置"
        remaining_usdt = (remaining_cny / exchange_rate).quantize(Decimal('0.00'),
                                                                  rounding=ROUND_DOWN) if exchange_rate > 0 else Decimal(
            '0')

        bill = ["<b>═══ 实时详细账单 ═══</b>"]

        if income:
            bill.append(f"\n<b>【入款明细】（{len(income)}笔）</b>")
            for t in income:
                try:
                    chat_id_str = str(chat_id)
                    if chat_id_str.startswith("-100"):
                        chat_id_part = chat_id_str[4:]
                        url = f"https://t.me/c/{chat_id_part}/{t.get('original_msg_id', 0)}"
                    else:
                        url = f"https://t.me/c/{chat_id_str}/{t.get('original_msg_id', 0)}"

                    fee_amount = (Decimal(t["raw"]) - Decimal(t["actual"])).quantize(Decimal('0.00'))
                    bill.append(
                        f"│ 时间: {t.get('time', '未知时间')}\n"
                        f"│ 金额: <a href='{url}'>+{Decimal(t['raw']):.2f}元</a>\n"
                        f"│ 手续费({Decimal(t['fee']):.2f}%): -{fee_amount:.2f}元\n"
                        f"│ 实际到账: <b>{Decimal(t['actual']):.2f}元</b>\n"
                    )
                except Exception as e:
                    logger.error(f"入账记录异常: {str(e)}")
                    continue

        if outcome:
            bill.append(f"<b>【出款明细】（{len(outcome)}笔）</b>")
            for t in outcome:
                try:
                    chat_id_str = str(chat_id)
                    if chat_id_str.startswith("-100"):
                        chat_id_part = chat_id_str[4:]
                        url = f"https://t.me/c/{chat_id_part}/{t.get('original_msg_id', 0)}"
                    else:
                        url = f"https://t.me/c/{chat_id_str}/{t.get('original_msg_id', 0)}"

                    bill.append(
                        f"│ 时间: {t.get('time', '未知时间')}\n"
                        f"│ 出账金额: <a href='{url}'>-{Decimal(t['amount']):.2f}元</a>\n"
                    )
                except Exception as e:
                    logger.error(f"出账记录异常: {str(e)}")
                    continue

        bill.append("\n<b>════ 财务统计 ════</b>")
        bill.extend([
            f"▪ 当前汇率: <b>{rate_display}</b>",
            f"▪ 全局费率: <b>{service_fee:.2f}%</b>",
            f"▪ 当日入款: <b>{total_income:.2f}元</b>",
            f"▪ 当日出款: <b>{total_outcome:.2f}元</b>",
            "<b>════ 资金余额 ════</b>",
            f"▪ 人民币余额: <b>{remaining_cny:.2f}元</b>"
        ])

        if exchange_rate > 0:
            bill.append(f"▪ USDT余额: <b>{remaining_usdt:.2f}个</b>")

        bill.append("<b>═══════════</b>")
        return "\n".join(bill)
    except Exception as e:
        logger.error(f"账单生成失败: {str(e)}")
        return "⚠️ 账单生成失败，请联系客服"


# ==== 图片指令处理 ====
async def handle_image_with_caption(update: Update, context: ContextTypes.DEFAULT_TYPE):
    try:
        if not update.message or not update.message.photo:
            return

        caption = update.message.caption
        if not caption:
            await update.message.reply_text("⚠️ 图片未附带指令（如+100或-50）",
                                            reply_markup=get_keyboard(update.effective_chat.id))
            return

        chat_id = update.effective_chat.id
        user_id = update.effective_user.id

        if not check_permission(chat_id, user_id):
            await update.message.reply_text("❌ 您没有操作权限", reply_markup=get_keyboard(chat_id))
            return

        # 创建临时上下文
        temp_context = {
            "chat_id": chat_id,
            "user_id": user_id,
            "message_id": update.message.message_id,
            "text": caption
        }

        if re.match(INCOME_PATTERN, caption):
            await process_income(temp_context, update, context)
        elif re.match(OUTCOME_PATTERN, caption):
            await process_outcome(temp_context, update, context)
        else:
            await update.message.reply_text("⚠️ 图片描述未包含有效指令（如+100或-50）",
                                            reply_markup=get_keyboard(chat_id))
    except Exception as e:
        logger.error(f"图片指令处理失败: {str(e)}", exc_info=True)
        await update.message.reply_text("❌ 处理图片指令时出错", reply_markup=get_keyboard(chat_id))


async def process_income(context_data: dict, original_update: Update, context: ContextTypes.DEFAULT_TYPE):
    """独立处理收入逻辑"""
    try:
        group = get_group_data(context_data["chat_id"])
        time_str = datetime.now(tz).strftime("%Y/%m/%d %H:%M")

        parts = context_data["text"][1:].split('-')
        raw_amount = safe_calculate(parts[0])
        fee_percent = Decimal(group["service_fee"])

        if len(parts) > 1:
            fee_str = parts[1].replace('%', '').strip()
            fee_percent = safe_calculate(fee_str).quantize(Decimal('0.00'))

        fee_amount = (raw_amount * fee_percent / 100).quantize(Decimal('0.00'), rounding=ROUND_DOWN)
        actual_amount = (raw_amount - fee_amount).quantize(Decimal('0.00'))

        transaction_data = {
            "time": time_str,
            "type": "入账",
            "raw": str(raw_amount),
            "actual": str(actual_amount),
            "fee": str(fee_percent),
            "original_msg_id": context_data["message_id"]
        }
        group["current_transactions"].append(transaction_data)
        save_data(group_data)

        response = (
            f"✅ 入账成功\n"
            f"{generate_detailed_bill(context_data['chat_id'])}"
        )
        await original_update.message.reply_text(response, parse_mode='HTML',
                                                 reply_markup=get_keyboard(context_data['chat_id']))
    except Exception as e:
        await original_update.message.reply_text(f"❌ 入账失败：{str(e)}",
                                                 reply_markup=get_keyboard(context_data['chat_id']))


async def process_outcome(context_data: dict, original_update: Update, context: ContextTypes.DEFAULT_TYPE):
    """独立处理出账逻辑"""
    try:
        group = get_group_data(context_data["chat_id"])
        time_str = datetime.now(tz).strftime("%Y/%m/%d %H:%M")

        amount = safe_calculate(context_data["text"][1:])

        current_balance = Decimal(group["daily_initial"]) + sum(
            Decimal(t["actual"]) for t in group["current_transactions"] if t["type"] == "入账"
        ) - sum(Decimal(t["amount"]) for t in group["current_transactions"] if t["type"] == "出账")

        if amount > current_balance:
            await original_update.message.reply_text(
                f"❌ 出账失败：余额不足（可用：{current_balance:.2f}元）",
                reply_markup=get_keyboard(context_data['chat_id'])
            )
            return

        transaction_data = {
            "time": time_str,
            "type": "出账",
            "amount": str(amount),
            "original_msg_id": context_data["message_id"]
        }
        group["current_transactions"].append(transaction_data)
        save_data(group_data)
        await original_update.message.reply_text(
            f"✅ 出账成功\n{generate_detailed_bill(context_data['chat_id'])}",
            parse_mode='HTML',
            reply_markup=get_keyboard(context_data['chat_id'])
        )
    except Exception as e:
        await original_update.message.reply_text(f"❌ 出账失败：{str(e)}",
                                                 reply_markup=get_keyboard(context_data['chat_id']))


# ================

# ==== 主程序 ====
if __name__ == "__main__":
    scheduler = AsyncIOScheduler(timezone=TIMEZONE)
    scheduler.add_job(carry_over_task, CronTrigger(hour=0, minute=0))

    application = Application.builder().token(BOT_TOKEN).build()

    handlers = [
        CommandHandler("start", handle_start),
        CommandHandler("add", add_operator),
        CommandHandler("sub", remove_operator),
        CommandHandler("adda", add_temporary_access),
        CommandHandler("subb", remove_temporary_access),
        CommandHandler("ls", list_grants),
        MessageHandler(filters.StatusUpdate.NEW_CHAT_MEMBERS, on_new_chat_members),
        MessageHandler(filters.Regex(INCOME_PATTERN), handle_income),
        MessageHandler(filters.Regex(OUTCOME_PATTERN), handle_outcome),
        MessageHandler(filters.Regex(RATE_PATTERN), handle_rate_setting),
        MessageHandler(filters.Regex(FEE_PATTERN), handle_fee_setting),
        MessageHandler(filters.PHOTO & filters.CAPTION, handle_image_with_caption),
        MessageHandler(filters.Regex(r'^🆘 联系客服$'),
                       lambda u, c: u.message.reply_text(f"📞 客服联系：{YOUR_CONTACT}",
                                                         reply_markup=get_keyboard(u.effective_chat.id))),
        MessageHandler(filters.Regex(r"^📊 实时账单$"), handle_show_bill),
        MessageHandler(filters.Regex(r"^⚠️ 删除账单$"), delete_all),
        MessageHandler(filters.Regex(r"^👤 操作人$"), handle_show_operators),
    ]

    for handler in handlers:
        application.add_handler(handler)

    scheduler.start()
    application.run_polling()