import os
import sys
import sqlite3
from datetime import datetime

# 強制使用 UTF-8 編碼（解決 Windows 中文編碼問題）
sys.stdout.reconfigure(encoding='utf-8')
sys.stderr.reconfigure(encoding='utf-8')
os.environ["PYTHONIOENCODING"] = "utf-8"

from flask import Flask, render_template, request, jsonify, session, redirect, url_for
from dotenv import load_dotenv
from openai import OpenAI

# 載入 .env 檔案裡的環境變數
load_dotenv()

app = Flask(__name__)
app.secret_key = "sales-ai-secret-key-2026"

# 初始化 Groq 客戶端
client = OpenAI(
    api_key=os.getenv("GROQ_API_KEY"),
    base_url="https://api.groq.com/openai/v1"
)

# ========== 資料庫設定 ==========

DB_PATH = os.path.join(os.path.dirname(__file__), "sales.db")

def get_db():
    """取得資料庫連線"""
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row  # 讓查詢結果可以用欄位名稱取值
    return conn

def init_db():
    """初始化資料庫，建立資料表"""
    conn = get_db()
    conn.execute("""
        CREATE TABLE IF NOT EXISTS users (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            username TEXT UNIQUE NOT NULL,
            password TEXT NOT NULL,
            display_name TEXT NOT NULL
        )
    """)
    conn.execute("""
        CREATE TABLE IF NOT EXISTS visits (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            customer TEXT NOT NULL,
            visit_date TEXT NOT NULL,
            content TEXT NOT NULL,
            ai_summary TEXT DEFAULT '',
            created_at TEXT NOT NULL,
            FOREIGN KEY (user_id) REFERENCES users(id)
        )
    """)
    # 建立預設帳號（密碼：123456）
    existing = conn.execute("SELECT id FROM users WHERE username = 'admin'").fetchone()
    if not existing:
        conn.execute(
            "INSERT INTO users (username, password, display_name) VALUES (?, ?, ?)",
            ("admin", "123456", "管理員")
        )
    conn.commit()
    conn.close()

init_db()

# ========== 登入相關 ==========

@app.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "POST":
        username = request.form.get("username")
        password = request.form.get("password")

        conn = get_db()
        user = conn.execute(
            "SELECT * FROM users WHERE username = ? AND password = ?",
            (username, password)
        ).fetchone()
        conn.close()

        if user:
            session["user_id"] = user["id"]
            session["username"] = user["username"]
            session["display_name"] = user["display_name"]
            return redirect(url_for("home"))
        else:
            return render_template("login.html", error="帳號或密碼錯誤")

    return render_template("login.html")

@app.route("/logout")
def logout():
    session.clear()
    return redirect(url_for("login"))

# ========== 主要頁面 ==========

@app.route("/")
def home():
    if "user_id" not in session:
        return redirect(url_for("login"))
    return render_template("index.html", display_name=session.get("display_name"))

@app.route("/process", methods=["POST"])
def process():
    if "user_id" not in session:
        return redirect(url_for("login"))

    customer = request.form.get("customer")
    visit_date = request.form.get("visit_date")
    content = request.form.get("content")

    result = analyze_with_ai(customer, visit_date, content)

    # 存入資料庫
    conn = get_db()
    conn.execute(
        "INSERT INTO visits (user_id, customer, visit_date, content, ai_summary, created_at) VALUES (?, ?, ?, ?, ?, ?)",
        (session["user_id"], customer, visit_date, content, result["ai_summary"], datetime.now().strftime("%Y-%m-%d %H:%M:%S"))
    )
    conn.commit()
    conn.close()

    return render_template("result.html", result=result)

@app.route("/generate_email", methods=["POST"])
def generate_email():
    if "user_id" not in session:
        return jsonify({"email": "請先登入"})

    customer = request.form.get("customer")
    visit_date = request.form.get("visit_date")
    content = request.form.get("content")
    ai_summary = request.form.get("ai_summary")

    prompt = f"""根據以下客戶拜訪紀錄和 AI 整理結果，請幫我寫一封專業的 Follow-up Email。

客戶名稱：{customer}
拜訪日期：{visit_date}

拜訪內容：
{content}

AI 整理結果：
{ai_summary}

請寫一封繁體中文的 Follow-up Email，要求：
1. 信件主旨（Subject）
2. 專業但友善的語氣
3. 感謝客戶的時間
4. 確認會議中討論的重點
5. 提出具體的下一步行動
6. 結尾附上適當的敬語"""

    try:
        response = client.chat.completions.create(
            model="llama-3.3-70b-versatile",
            messages=[
                {"role": "system", "content": "你是專業的業務助理，擅長撰寫商務 Email。請用繁體中文回覆。"},
                {"role": "user", "content": prompt}
            ],
            temperature=0.5
        )
        email_content = response.choices[0].message.content
    except Exception as e:
        email_content = "Email 產生失敗，錯誤訊息：" + str(e)

    return jsonify({"email": email_content})

# ========== 歷史紀錄 ==========

@app.route("/history")
def history():
    if "user_id" not in session:
        return redirect(url_for("login"))

    # 取得搜尋和篩選參數
    search = request.args.get("search", "")
    date_from = request.args.get("date_from", "")
    date_to = request.args.get("date_to", "")

    conn = get_db()

    # 組合 SQL 查詢
    sql = "SELECT * FROM visits WHERE user_id = ?"
    params = [session["user_id"]]

    if search:
        sql += " AND (customer LIKE ? OR content LIKE ?)"
        params.extend([f"%{search}%", f"%{search}%"])

    if date_from:
        sql += " AND visit_date >= ?"
        params.append(date_from)

    if date_to:
        sql += " AND visit_date <= ?"
        params.append(date_to)

    sql += " ORDER BY created_at DESC"

    visits = conn.execute(sql, params).fetchall()
    conn.close()

    return render_template("history.html",
        visits=visits,
        search=search,
        date_from=date_from,
        date_to=date_to,
        display_name=session.get("display_name")
    )

@app.route("/visit/<int:visit_id>")
def view_visit(visit_id):
    if "user_id" not in session:
        return redirect(url_for("login"))

    conn = get_db()
    visit = conn.execute(
        "SELECT * FROM visits WHERE id = ? AND user_id = ?",
        (visit_id, session["user_id"])
    ).fetchone()
    conn.close()

    if not visit:
        return redirect(url_for("history"))

    result = {
        "customer": visit["customer"],
        "visit_date": visit["visit_date"],
        "content": visit["content"],
        "ai_summary": visit["ai_summary"],
        "char_count": len(visit["content"]),
        "line_count": len(visit["content"].strip().split("\n")),
        "created_at": visit["created_at"],
    }

    return render_template("result.html", result=result, from_history=True)

@app.route("/delete_visit/<int:visit_id>", methods=["POST"])
def delete_visit(visit_id):
    if "user_id" not in session:
        return redirect(url_for("login"))

    conn = get_db()
    conn.execute(
        "DELETE FROM visits WHERE id = ? AND user_id = ?",
        (visit_id, session["user_id"])
    )
    conn.commit()
    conn.close()

    return redirect(url_for("history"))

# ========== AI 分析函式 ==========

def analyze_with_ai(customer, visit_date, content):
    prompt = f"""你是專業的業務助理。請幫我整理以下客戶拜訪紀錄，產生結構化的摘要。

客戶名稱：{customer}
拜訪日期：{visit_date}
拜訪內容：
{content}

請用以下格式整理：

## 拜訪摘要
（用 2-3 句話總結這次拜訪的重點）

## 客戶需求
（列出客戶提到的需求或期望）

## 關鍵議題
（列出客戶面臨的問題或挑戰）

## 預算與決策
（關於預算、決策者、時程的資訊）

## 下一步行動
（建議的後續行動，要具體）"""

    try:
        response = client.chat.completions.create(
            model="llama-3.3-70b-versatile",
            messages=[
                {"role": "system", "content": "你是專業的業務助理，擅長整理客戶拜訪紀錄，提取重點並給出行動建議。請用繁體中文回覆。"},
                {"role": "user", "content": prompt}
            ],
            temperature=0.3
        )
        ai_summary = response.choices[0].message.content
    except Exception as e:
        ai_summary = "AI 整理失敗，錯誤訊息：" + str(e) + "\n\n以下為基本關鍵字分析：\n" + basic_analyze(content)

    info = {
        "customer": customer,
        "visit_date": visit_date,
        "content": content,
        "char_count": len(content),
        "line_count": len(content.strip().split("\n")),
        "ai_summary": ai_summary,
    }

    return info

def basic_analyze(content):
    lines = [line.strip() for line in content.split("\n") if line.strip()]
    keywords = {
        "預算": ["預算", "價格", "費用", "報價", "金額"],
        "需求": ["需求", "想要", "需要", "希望", "功能"],
        "問題": ["問題", "困難", "痛點", "挑戰", "擔心"],
        "決策": ["決定", "決策", "老闆", "主管", "拍板"],
        "時間": ["期限", "截止", "上線", "時程", "何時"],
    }

    parts = []
    for category, words in keywords.items():
        for line in lines:
            for word in words:
                if word in line:
                    parts.append("【" + category + "】" + line)
                    break

    if parts:
        return "\n".join(parts)
    else:
        return "未偵測到特定關鍵字"

if __name__ == "__main__":
    app.run(debug=True)
