import sqlite3
import re
import os
import time
import json
from datetime import datetime
from functools import wraps
from flask import Flask, render_template, request, redirect, url_for, session, flash
from werkzeug.security import generate_password_hash, check_password_hash
from werkzeug.utils import secure_filename

# from transformers import pipeline
# from PIL import Image
ALLOWED_EXTENSIONS = {'png', 'jpg', 'jpeg',
                      'gif', 'webp', 'mp4', 'webm', 'mov'}

# Универсальные пути (работают и локально, и на сервере)
BASE_DIR = os.path.dirname(os.path.abspath(__file__))

app = Flask(__name__,
            template_folder=os.path.join(BASE_DIR, 'templates'),
            static_folder=os.path.join(BASE_DIR, 'static'),
            static_url_path='/static')

app.secret_key = 'твой_секретный_ключ'
SITE_TITLE = "Twitch-CHRONICLE"
DB_NAME = os.path.join(BASE_DIR, 'newspaper.db')
UPLOAD_FOLDER = os.path.join(BASE_DIR, 'static', 'uploads')

# try:
#    nsfw_classifier = pipeline("image-classification", model="Falconsai/nsfw_image_detection")
# except Exception as e:
#    print(f"Не удалось загрузить модель модерации изображений: {e}")
#    nsfw_classifier = None

# def is_image_safe(file_path):
#    if not nsfw_classifier:
#        return True
#    try:
#        image = Image.open(file_path)
#       results = nsfw_classifier(image)
#     for res in results:
#           if res['label'] == 'nsfw' and res['score'] > 0.75:
#               return False
#       return True
#   except Exception as e:
#       print(f"Ошибка при анализе изображения нейросетью: {e}")
#       return True


def is_image_safe(file_path):
    # Нейросеть отключена, чтобы не перегружать хостинг
    return True


def get_db():
    conn = sqlite3.connect(DB_NAME)
    conn.row_factory = sqlite3.Row
    return conn


def init_db():
    with get_db() as conn:
        conn.execute('''
            CREATE TABLE IF NOT EXISTS users (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                username TEXT UNIQUE NOT NULL,
                email TEXT,
                password TEXT NOT NULL,
                is_admin INTEGER DEFAULT 0,
                is_editor INTEGER DEFAULT 0,
                is_banned INTEGER DEFAULT 0,
                bio TEXT,
                avatar TEXT,
                is_official INTEGER DEFAULT 0,
                twitch_link TEXT,
                ip_address TEXT
            )
        ''')

        cursor = conn.execute("PRAGMA table_info(users)")
        columns = [col['name'] for col in cursor.fetchall()]
        if 'email' not in columns:
            conn.execute('ALTER TABLE users ADD COLUMN email TEXT')
        if 'is_editor' not in columns:
            conn.execute(
                'ALTER TABLE users ADD COLUMN is_editor INTEGER DEFAULT 0')
        if 'is_banned' not in columns:
            conn.execute(
                'ALTER TABLE users ADD COLUMN is_banned INTEGER DEFAULT 0')
        if 'bio' not in columns:
            conn.execute('ALTER TABLE users ADD COLUMN bio TEXT')
        if 'avatar' not in columns:
            conn.execute('ALTER TABLE users ADD COLUMN avatar TEXT')
        if 'is_official' not in columns:
            conn.execute(
                'ALTER TABLE users ADD COLUMN is_official INTEGER DEFAULT 0')
        if 'twitch_link' not in columns:
            conn.execute('ALTER TABLE users ADD COLUMN twitch_link TEXT')
        if 'ip_address' not in columns:
            conn.execute('ALTER TABLE users ADD COLUMN ip_address TEXT')

        admin_count = conn.execute(
            'SELECT COUNT(*) FROM users WHERE is_admin = 1').fetchone()[0]
        if admin_count == 0:
            conn.execute(
                'UPDATE users SET is_admin = 1, is_editor = 1, is_official = 1 WHERE id = (SELECT MIN(id) FROM users)')
            conn.commit()

        conn.execute('''
            CREATE TABLE IF NOT EXISTS articles (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                title TEXT NOT NULL,
                tag TEXT NOT NULL,
                content TEXT,
                author TEXT NOT NULL,
                source_link TEXT,
                video_link TEXT,
                created_at TEXT NOT NULL,
                status TEXT DEFAULT 'published'
            )
        ''')

        cursor_art = conn.execute("PRAGMA table_info(articles)")
        art_columns = [col['name'] for col in cursor_art.fetchall()]
        if 'status' not in art_columns:
            conn.execute(
                "ALTER TABLE articles ADD COLUMN status TEXT DEFAULT 'published'")
            conn.commit()

        conn.execute('''
            CREATE TABLE IF NOT EXISTS twitch_reports (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                channel TEXT NOT NULL,
                reporter TEXT NOT NULL,
                reason TEXT,
                stream_uptime TEXT NOT NULL,
                created_at TEXT NOT NULL,
                is_resolved INTEGER DEFAULT 0
            )
        ''')

        conn.execute('''
            CREATE TABLE IF NOT EXISTS submissions (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                title TEXT NOT NULL,
                tag TEXT NOT NULL,
                content TEXT NOT NULL,
                source_link TEXT,
                video_link TEXT,
                user_id INTEGER NOT NULL,
                username TEXT NOT NULL,
                status TEXT DEFAULT 'pending',
                created_at TEXT NOT NULL
            )
        ''')

        conn.execute('''
            CREATE TABLE IF NOT EXISTS comments (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                article_id INTEGER NOT NULL,
                user_id INTEGER NOT NULL,
                username TEXT NOT NULL,
                content TEXT NOT NULL,
                created_at TEXT NOT NULL,
                FOREIGN KEY (article_id) REFERENCES articles (id) ON DELETE CASCADE,
                FOREIGN KEY (user_id) REFERENCES users (id) ON DELETE CASCADE
            )
        ''')

        conn.execute('''
            CREATE TABLE IF NOT EXISTS site_stats (
                id INTEGER PRIMARY KEY,
                total_visits INTEGER DEFAULT 0
            )
        ''')
        conn.execute(
            'INSERT OR IGNORE INTO site_stats (id, total_visits) VALUES (1, 0)')

        conn.execute('''
            CREATE TABLE IF NOT EXISTS online_visitors (
                visitor_id TEXT PRIMARY KEY,
                last_seen INTEGER
            )
        ''')
        # Таблица для лайков

        conn.execute('''
            CREATE TABLE IF NOT EXISTS likes (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                article_id INTEGER NOT NULL,
                user_id INTEGER NOT NULL,
                type TEXT NOT NULL DEFAULT 'like',
                UNIQUE(article_id, user_id), 
                FOREIGN KEY (article_id) REFERENCES articles (id) ON DELETE CASCADE,
                FOREIGN KEY (user_id) REFERENCES users (id) ON DELETE CASCADE
            )
        ''')

        conn.commit()


def parse_media_files(video_link_str):
    if not video_link_str:
        return []

    # Пытаемся распарсить JSON
    try:
        paths = json.loads(video_link_str)
        if not isinstance(paths, list):
            paths = [video_link_str]
    except Exception:
        # Если это не JSON, значит, там просто строка
        paths = [video_link_str]

    media_list = []
    for item in paths:
        if not item:
            continue
        # Если это локальный файл
        if 'uploads/' in item or not item.startswith('http'):
            # Убираем лишние кавычки, скобки и слово static/
            clean_path = item.replace(
                'static/', '').replace('[', '').replace(']', '').replace('"', '').replace("'", "")
            if not clean_path.startswith('uploads/'):
                clean_path = f"uploads/{clean_path}"

            ext = clean_path.rsplit(
                '.', 1)[1].lower() if '.' in clean_path else ''
            m_type = "local_image" if ext in {
                'png', 'jpg', 'jpeg', 'gif', 'webp'} else "local_video"
            media_list.append({'url': clean_path, 'type': m_type})

    return media_list


def delete_media_files(video_link_str):
    if not video_link_str:
        return
    try:
        paths = json.loads(video_link_str)
        if not isinstance(paths, list):
            paths = [video_link_str]
    except Exception:
        paths = [video_link_str]

    for link in paths:
        if link and ('uploads/' in link or not link.startswith('http')):
            clean_path = link.replace('static/', '')
            if not clean_path.startswith('uploads/'):
                clean_path = f"uploads/{clean_path}"
            full_path = os.path.join(app.root_path, 'static', clean_path)
            try:
                if os.path.exists(full_path):
                    os.remove(full_path)
            except Exception:
                pass


def allowed_file(filename):
    return '.' in filename and filename.rsplit('.', 1)[1].lower() in ALLOWED_EXTENSIONS


def save_file(file_obj, prefix="file"):
    if not file_obj or file_obj.filename == '':
        return None
    if not allowed_file(file_obj.filename):
        return None

    filename = secure_filename(file_obj.filename)
    filename = f"{prefix}_{int(time.time())}_{os.urandom(3).hex()}_{filename}"

    upload_dir = os.path.join(app.root_path, 'static', 'uploads')
    os.makedirs(upload_dir, exist_ok=True)

    file_path = os.path.join(upload_dir, filename)
    file_obj.save(file_path)

    # ВОТ ЗДЕСЬ нужно менять права (после того как файл сохранен)
    try:
        os.chmod(file_path, 0o777)
    except Exception as e:
        print(f"Не удалось изменить права: {e}")

    ext = filename.rsplit('.', 1)[1].lower() if '.' in filename else ''
    if ext in {'png', 'jpg', 'jpeg', 'webp'}:
        if not is_image_safe(file_path):
            try:
                os.remove(file_path)
            except:
                pass
            return "nsfw_error"

    return f"uploads/{filename}"


def save_multiple_files(files_list, prefix="media"):
    saved_paths = []
    for f in files_list:
        if f and f.filename != '':
            res = save_file(f, prefix=prefix)
            if res == "nsfw_error":
                for p in saved_paths:
                    full_p = os.path.join(app.root_path, 'static', p)
                    try:
                        if os.path.exists(full_p):
                            os.remove(full_p)
                    except:
                        pass
                return "nsfw_error"
            elif res:
                saved_paths.append(res)
    return saved_paths


init_db()


@app.context_processor
def inject_globals():
    current_user = None
    pending_count = 0
    total_visits = 0
    online_count = 1
    twitch_reports = []

    with get_db() as conn:
        total_row = conn.execute(
            'SELECT total_visits FROM site_stats WHERE id = 1').fetchone()
        if total_row:
            total_visits = total_row['total_visits']

        online_row = conn.execute(
            'SELECT COUNT(*) as cnt FROM online_visitors').fetchone()
        if online_row:
            online_count = online_row['cnt']

        if 'user_id' in session:
            current_user = conn.execute(
                'SELECT * FROM users WHERE id = ?', (session['user_id'],)).fetchone()
            if current_user and (current_user['is_admin'] or current_user['is_editor']):
                pending_count = conn.execute(
                    "SELECT COUNT(*) FROM submissions WHERE status = 'pending'").fetchone()[0]
                twitch_reports = conn.execute(
                    "SELECT * FROM twitch_reports WHERE is_resolved = 0 ORDER BY id DESC LIMIT 10"
                ).fetchall()

    return dict(
        site_title=SITE_TITLE,
        current_user=current_user,
        pending_count=pending_count,
        total_visits=total_visits,
        online_count=online_count,
        twitch_reports=twitch_reports
    )


@app.before_request
def check_user_status():
    if request.endpoint == 'static':
        return

    now = int(time.time())
    real_ip = request.headers.get(
        'CF-Connecting-IP') or request.headers.get('X-Forwarded-For') or request.remote_addr
    visitor_id = f"user_{session['user_id']}" if 'user_id' in session else f"ip_{real_ip}"

    with get_db() as conn:
        if not session.get('visited'):
            session['visited'] = True
            conn.execute(
                'UPDATE site_stats SET total_visits = total_visits + 1 WHERE id = 1')

        conn.execute(
            'INSERT OR REPLACE INTO online_visitors (visitor_id, last_seen) VALUES (?, ?)', (visitor_id, now))
        conn.execute(
            'DELETE FROM online_visitors WHERE last_seen < ?', (now - 300,))

        if 'user_id' in session:
            user = conn.execute(
                'SELECT * FROM users WHERE id = ?', (session['user_id'],)).fetchone()
            if not user or user['is_banned']:
                conn.commit()
                session.clear()
                flash('Ваш аккаунт был заблокирован или удален.')
                return redirect(url_for('login'))
            session['is_admin'] = bool(user['is_admin'])
            session['is_editor'] = bool(user['is_editor'])

        conn.commit()


def login_required(f):
    @wraps(f)
    def decorated_function(*args, **kwargs):
        if 'user_id' not in session:
            flash('Сначала нужно войти в аккаунт!')
            return redirect(url_for('login'))
        return f(*args, **kwargs)
    return decorated_function


def editor_required(f):
    @wraps(f)
    def decorated_function(*args, **kwargs):
        if 'user_id' not in session:
            flash('Сначала нужно войти в аккаунт!')
            return redirect(url_for('login'))
        with get_db() as conn:
            user = conn.execute(
                'SELECT is_admin, is_editor FROM users WHERE id = ?', (session['user_id'],)).fetchone()
        if not user or (not user['is_admin'] and not user['is_editor']):
            flash('Доступ только для редакторов и администраторов!')
            return redirect(url_for('index'))
        return f(*args, **kwargs)
    return decorated_function


def admin_required(f):
    @wraps(f)
    def decorated_function(*args, **kwargs):
        if 'user_id' not in session:
            flash('Сначала нужно войти в аккаунт!')
            return redirect(url_for('login'))
        with get_db() as conn:
            user = conn.execute(
                'SELECT is_admin FROM users WHERE id = ?', (session['user_id'],)).fetchone()
        if not user or not user['is_admin']:
            flash('Доступ только для главного администратора!')
            return redirect(url_for('index'))
        return f(*args, **kwargs)
    return decorated_function


@app.route('/')
def index():
    with get_db() as conn:
        user_id = session.get('user_id', 0)

        raw_articles = conn.execute('''
            SELECT articles.*, 
                   users.is_official as author_is_official, 
                   users.avatar as author_avatar,
                   (SELECT COUNT(*) FROM likes WHERE likes.article_id = articles.id AND type = 'like') as likes_count,
                   (SELECT COUNT(*) FROM likes WHERE likes.article_id = articles.id AND type = 'dislike') as dislikes_count,
                   (SELECT type FROM likes WHERE likes.article_id = articles.id AND likes.user_id = ?) as user_vote
            FROM articles 
            LEFT JOIN users ON articles.author = users.username 
            WHERE articles.status = 'published'
            ORDER BY articles.id DESC
        ''', (user_id,)).fetchall()

    articles = []
    for art in raw_articles:
        art_dict = dict(art)
        media = parse_media_files(art['video_link'])
        art_dict['media_list'] = media
        # Оставляем старые поля для обратной совместимости, если шаблоны еще не обновлены
        art_dict['embed_video'] = media[0]['url'] if media else None
        art_dict['video_type'] = media[0]['type'] if media else None
        articles.append(art_dict)

    return render_template('index.html', articles=articles)


@app.route('/register', methods=['GET', 'POST'])
def register():
    if request.method == 'POST':
        username = request.form['username'].strip()
        email = request.form.get('email', '').strip().lower()
        password = request.form['password']
        user_ip = request.remote_addr

        if not username or not password:
            flash('Заполни обязательные поля!')
            return redirect(url_for('register'))

        if len(username) < 3 or len(username) > 20:
            flash('❌ Никнейм должен быть от 3 до 20 символов!')
            return redirect(url_for('register'))

        if not re.match(r'^[A-Za-z0-9_]+$', username):
            flash(
                '❌ Никнейм может содержать только английские буквы, цифры и знак подчеркивания!')
            return redirect(url_for('register'))

        with get_db() as conn:
            banned_ip_check = conn.execute(
                'SELECT 1 FROM users WHERE ip_address = ? AND is_banned = 1', (user_ip,)).fetchone()
            if banned_ip_check:
                flash('❌ Регистрация с вашего устройства заблокирована администрацией!')
                return redirect(url_for('register'))

            user_count = conn.execute(
                'SELECT COUNT(*) FROM users').fetchone()[0]
            is_admin = 1 if user_count == 0 else 0
            is_editor = 1 if user_count == 0 else 0
            is_official = 1 if user_count == 0 else 0

            try:
                conn.execute(
                    'INSERT INTO users (username, email, password, is_admin, is_editor, is_banned, is_official, ip_address) VALUES (?, ?, ?, ?, ?, 0, ?, ?)',
                    (username, email, generate_password_hash(password),
                     is_admin, is_editor, is_official, user_ip)
                )
                conn.commit()

                flash('Регистрация успешна! Теперь можно войти. :3')
                return redirect(url_for('login'))
            except sqlite3.IntegrityError:
                flash(
                    '❌ Такой никнейм уже занят (или зарезервирован за заблокированным аккаунтом) :(')

    return render_template('register.html')


@app.route('/login', methods=['GET', 'POST'])
def login():
    if request.method == 'POST':
        username = request.form['username'].strip()
        password = request.form['password']
        user_ip = request.remote_addr

        with get_db() as conn:
            user = conn.execute(
                'SELECT * FROM users WHERE username = ?', (username,)).fetchone()

            if user and check_password_hash(user['password'], password):
                if user['is_banned']:
                    flash('Ваш аккаунт заблокирован.')
                    return redirect(url_for('login'))

                conn.execute(
                    'UPDATE users SET ip_address = ? WHERE id = ?', (user_ip, user['id']))
                conn.commit()

                session['user_id'] = user['id']
                session['username'] = user['username']
                session['is_admin'] = bool(user['is_admin'])
                session['is_editor'] = bool(user['is_editor'])
                flash(f'С возвращением, {user["username"]}! :3')
                return redirect(url_for('index'))
            else:
                flash('Неверный логин или пароль.')

    return render_template('login.html')


@app.route('/logout')
def logout():
    session.clear()
    flash('Ты вышел из аккаунта.')
    return redirect(url_for('index'))


@app.route('/profile/<username>')
def profile(username):
    with get_db() as conn:
        profile_user = conn.execute(
            'SELECT * FROM users WHERE username = ?', (username,)).fetchone()
        if not profile_user:
            flash('Пользователь не найден!')
            return redirect(url_for('index'))

        user_articles = conn.execute('''
            SELECT articles.*, users.is_official as author_is_official, users.avatar as author_avatar 
            FROM articles 
            LEFT JOIN users ON articles.author = users.username 
            WHERE articles.author = ? AND articles.status = 'published'
            ORDER BY articles.id DESC
        ''', (username,)).fetchall()

    return render_template('profile.html', profile_user=profile_user, user_articles=user_articles)


@app.route('/profiles')
def profiles_list():
    with get_db() as conn:
        users = conn.execute(
            'SELECT id, username, bio, avatar, is_admin, is_editor, is_official FROM users WHERE is_banned = 0 ORDER BY id ASC').fetchall()
    return render_template('profiles.html', users=users)


@app.route('/profile/edit', methods=['GET', 'POST'])
@login_required
def edit_profile():
    with get_db() as conn:
        user = conn.execute('SELECT * FROM users WHERE id = ?',
                            (session['user_id'],)).fetchone()

        if request.method == 'POST':
            bio = request.form.get('bio', '').strip()
            if len(bio) > 500:
                flash('❌ Биография слишком длинная (максимум 500 символов)!')
                return redirect(url_for('edit_profile'))

            twitch_link = user['twitch_link']
            if user['is_official']:
                twitch_link = request.form.get('twitch_link', '').strip()

            avatar_file = request.files.get('avatar')
            avatar_path = user['avatar']
            if avatar_file and avatar_file.filename != '':
                uploaded_avatar = save_file(avatar_file, prefix="avatar")
                if uploaded_avatar == "nsfw_error":
                    flash(
                        '❌ Ошибка безопасности: Изображение содержит запрещенный контент (18+) и было отклонено!')
                    return redirect(url_for('edit_profile'))
                elif uploaded_avatar:
                    avatar_path = uploaded_avatar

            conn.execute('UPDATE users SET bio = ?, avatar = ?, twitch_link = ? WHERE id = ?',
                         (bio, avatar_path, twitch_link, session['user_id']))
            conn.commit()
            flash('Профиль успешно обновлен! :3')
            return redirect(url_for('profile', username=user['username']))

    return render_template('edit_profile.html', user=user)


@app.route('/submit', methods=['GET', 'POST'])
@login_required
def submit_news():
    if request.method == 'POST':
        last_submit = session.get('last_submit_time', 0)
        if time.time() - last_submit < 30:
            flash('⏳ Подождите 30 секунд перед отправкой следующей заявки!')
            return redirect(url_for('submit_news'))

        title = request.form['title'].strip()
        tag = request.form['tag'].strip()
        content = request.form['content'].strip()
        source_link = request.form.get('source_link', '').strip()

        if len(title) > 100:
            flash('❌ Заголовок слишком длинный! Максимум 100 символов.')
            return redirect(url_for('submit_news'))
        if len(content) > 5000:
            flash('❌ Текст статьи слишком длинный! Максимум 5000 символов.')
            return redirect(url_for('submit_news'))

        video_files = request.files.getlist('video_file')
        saved_list = save_multiple_files(video_files, prefix="media")
        if saved_list == "nsfw_error":
            flash(
                '❌ Ошибка безопасности: Один из файлов содержит запрещенный контент (18+)!')
            return redirect(url_for('submit_news'))

        video_link = json.dumps(saved_list) if saved_list else ''
        now = datetime.now().strftime('%d.%m.%Y %H:%M')

        with get_db() as conn:
            conn.execute('''
                INSERT INTO submissions (title, tag, content, source_link, video_link, user_id, username, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            ''', (title, tag, content, source_link, video_link, session['user_id'], session['username'], now))
            conn.commit()

        session['last_submit_time'] = time.time()
        flash('Заявка отправлена в редакцию! После проверки она появится в газете.')
        return redirect(url_for('index'))

    return render_template('submit.html')


@app.route('/admin', methods=['GET', 'POST'])
@editor_required
def admin_panel():
    with get_db() as conn:
        if request.method == 'POST':
            last_pub = session.get('last_pub_time', 0)
            if time.time() - last_pub < 15:
                flash('⏳ Подождите 15 секунд перед публикацией следующей статьи!')
                return redirect(url_for('admin_panel'))

            title = request.form['title'].strip()
            tag = request.form['tag'].strip()
            content = request.form.get('content', '').strip()
            source_link = request.form.get('source_link', '').strip()

            status = 'draft' if 'save_draft' in request.form else 'published'

            if not session.get('is_admin') and not content:
                flash('❌ Редакторам обязательно нужно заполнять текст заметки!')
                return redirect(url_for('admin_panel'))

            if len(title) > 100:
                flash('❌ Заголовок слишком длинный! Максимум 100 символов.')
                return redirect(url_for('admin_panel'))
            if len(content) > 5000:
                flash('❌ Текст статьи слишком длинный! Максимум 5000 символов.')
                return redirect(url_for('admin_panel'))

            video_files = request.files.getlist('video_file')
            saved_list = save_multiple_files(video_files, prefix="media")
            if saved_list == "nsfw_error":
                flash(
                    '❌ Ошибка безопасности: Один из файлов содержит запрещенный контент (18+)!')
                return redirect(url_for('admin_panel'))

            video_link = json.dumps(saved_list) if saved_list else ''
            now = datetime.now().strftime('%d.%m.%Y')

            conn.execute('''
                INSERT INTO articles (title, tag, content, author, source_link, video_link, created_at, status)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            ''', (title, tag, content, session['username'], source_link, video_link, now, status))
            conn.commit()

            session['last_pub_time'] = time.time()
            if status == 'draft':
                flash('💾 Заметка успешно сохранена в черновики!')
            else:
                flash('Выпуск опубликован на главной!')
            return redirect(url_for('admin_panel'))

        submissions = conn.execute(
            "SELECT * FROM submissions WHERE status = 'pending' ORDER BY id DESC").fetchall()
        articles = conn.execute(
            "SELECT * FROM articles ORDER BY id DESC").fetchall()
        users_list = conn.execute(
            "SELECT id, username, email, bio, is_admin, is_editor, is_banned, is_official FROM users ORDER BY id ASC").fetchall()

    return render_template('admin.html', submissions=submissions, articles=articles, users_list=users_list)


@app.route('/api/pending_count')
@editor_required
def api_pending_count():
    with get_db() as conn:
        count = conn.execute(
            "SELECT COUNT(*) FROM submissions WHERE status = 'pending'").fetchone()[0]
    return {'count': count}


@app.route('/admin/publish_draft/<int:art_id>')
@editor_required
def publish_draft(art_id):
    with get_db() as conn:
        conn.execute(
            "UPDATE articles SET status = 'published' WHERE id = ?", (art_id,))
        conn.commit()
        flash('🚀 Черновик успешно опубликован в газете!')
    return redirect(url_for('admin_panel'))


@app.route('/admin/edit_submission/<int:sub_id>', methods=['GET', 'POST'])
@editor_required
def edit_submission(sub_id):
    with get_db() as conn:
        submission = conn.execute(
            'SELECT * FROM submissions WHERE id = ?', (sub_id,)).fetchone()

        if not submission:
            flash('Заявка не найдена.')
            return redirect(url_for('admin_panel'))

        if request.method == 'POST':
            title = request.form['title'].strip()
            tag = request.form['tag'].strip()
            content = request.form['content'].strip()
            source_link = request.form.get('source_link', '').strip()
            remove_media = request.form.get('remove_media') == '1'

            if len(title) > 100:
                flash('❌ Заголовок слишком длинный! Максимум 100 символов.')
                return redirect(url_for('edit_submission', sub_id=sub_id))
            if len(content) > 5000:
                flash('❌ Текст слишком длинный! Максимум 5000 символов.')
                return redirect(url_for('edit_submission', sub_id=sub_id))

            final_video_link = submission['video_link']

            if remove_media:
                delete_media_files(final_video_link)
                final_video_link = ''

            video_files = request.files.getlist('video_file')
            saved_list = save_multiple_files(video_files, prefix="media")
            if saved_list == "nsfw_error":
                flash('❌ Ошибка безопасности: Картинка содержит 18+ контент!')
                return redirect(url_for('edit_submission', sub_id=sub_id))
            elif saved_list:
                existing = []
                if final_video_link:
                    try:
                        existing = json.loads(final_video_link)
                        if not isinstance(existing, list):
                            existing = [final_video_link]
                    except:
                        existing = [final_video_link]
                final_video_link = json.dumps(existing + saved_list)

            conn.execute('''
                UPDATE submissions 
                SET title = ?, tag = ?, content = ?, source_link = ?, video_link = ?
                WHERE id = ?
            ''', (title, tag, content, source_link, final_video_link, sub_id))
            conn.commit()

            flash('Заявка успешно обновлена!')
            return redirect(url_for('admin_panel'))

    return render_template('edit_submission.html', submission=submission)


@app.route('/admin/approve/<int:sub_id>')
@editor_required
def approve_submission(sub_id):
    with get_db() as conn:
        sub = conn.execute(
            'SELECT * FROM submissions WHERE id = ?', (sub_id,)).fetchone()
        if sub:
            now = datetime.now().strftime('%d.%m.%Y')
            conn.execute('''
                INSERT INTO articles (title, tag, content, author, source_link, video_link, created_at, status)
                VALUES (?, ?, ?, ?, ?, ?, ?, 'published')
            ''', (sub['title'], sub['tag'], sub['content'], sub['username'], sub['source_link'], sub['video_link'], now))
            conn.execute(
                "UPDATE submissions SET status = 'approved' WHERE id = ?", (sub_id,))
            conn.commit()
            flash('Заявка одобрена и опубликована в газете!')
    return redirect(url_for('admin_panel'))


@app.route('/admin/edit_user/<int:user_id>', methods=['GET', 'POST'])
@admin_required
def admin_edit_user(user_id):
    with get_db() as conn:
        target_user = conn.execute(
            'SELECT * FROM users WHERE id = ?', (user_id,)).fetchone()
        if not target_user:
            flash('Пользователь не найден!')
            return redirect(url_for('admin_panel'))

        if request.method == 'POST':
            new_username = request.form['username'].strip()
            new_email = request.form.get('email', '').strip()
            new_bio = request.form.get('bio', '').strip()
            new_twitch = request.form.get('twitch_link', '').strip()

            if not new_username:
                flash('❌ Никнейм не может быть пустым!')
                return redirect(url_for('admin_edit_user', user_id=user_id))

            if len(new_username) < 3 or len(new_username) > 20:
                flash('❌ Никнейм должен быть от 3 до 20 символов!')
                return redirect(url_for('admin_edit_user', user_id=user_id))

            if not re.match(r'^[A-Za-z0-9_]+$', new_username):
                flash(
                    '❌ Никнейм может содержать только английские буквы, цифры и знак подчеркивания!')
                return redirect(url_for('admin_edit_user', user_id=user_id))

            avatar_path = target_user['avatar']
            avatar_file = request.files.get('avatar')
            if avatar_file and avatar_file.filename != '':
                uploaded_avatar = save_file(avatar_file, prefix="avatar")
                if uploaded_avatar == "nsfw_error":
                    flash('❌ Ошибка безопасности: Картинка содержит 18+ контент!')
                    return redirect(url_for('admin_edit_user', user_id=user_id))
                elif uploaded_avatar:
                    avatar_path = uploaded_avatar

            try:
                conn.execute('''
                    UPDATE users 
                    SET username = ?, email = ?, bio = ?, avatar = ?, twitch_link = ? 
                    WHERE id = ?
                ''', (new_username, new_email, new_bio, avatar_path, new_twitch, user_id))
                conn.commit()
                flash(
                    f'✅ Профиль пользователя {new_username} успешно обновлен!')
                return redirect(url_for('admin_panel'))
            except sqlite3.IntegrityError:
                flash('❌ Такой никнейм уже занят другим пользователем!')
                return redirect(url_for('admin_edit_user', user_id=user_id))

    return render_template('admin_edit_user.html', target_user=target_user)


@app.route('/admin/toggle_editor/<int:user_id>')
@admin_required
def toggle_editor(user_id):
    if user_id == 1:
        flash('Нельзя изменять права главного создателя!')
        return redirect(url_for('admin_panel'))
    with get_db() as conn:
        user = conn.execute(
            'SELECT * FROM users WHERE id = ?', (user_id,)).fetchone()
        if user:
            new_status = 0 if user['is_editor'] else 1
            conn.execute(
                'UPDATE users SET is_editor = ? WHERE id = ?', (new_status, user_id))
            conn.commit()
            flash(f'Права редактора для {user["username"]} изменены!')
    return redirect(url_for('admin_panel'))


@app.route('/admin/toggle_admin/<int:user_id>')
@admin_required
def toggle_admin(user_id):
    if user_id == 1:
        flash('Нельзя изменять права главного администратора!')
        return redirect(url_for('admin_panel'))
    with get_db() as conn:
        user = conn.execute(
            'SELECT * FROM users WHERE id = ?', (user_id,)).fetchone()
        if user:
            new_status = 0 if user['is_admin'] else 1
            new_editor = 1 if new_status == 1 else user['is_editor']
            conn.execute('UPDATE users SET is_admin = ?, is_editor = ? WHERE id = ?',
                         (new_status, new_editor, user_id))
            conn.commit()
            flash(f'Права администратора для {user["username"]} изменены!')
    return redirect(url_for('admin_panel'))


@app.route('/admin/toggle_official/<int:user_id>')
@admin_required
def toggle_official(user_id):
    with get_db() as conn:
        user = conn.execute(
            'SELECT * FROM users WHERE id = ?', (user_id,)).fetchone()
        if user:
            new_status = 0 if user['is_official'] else 1
            conn.execute(
                'UPDATE users SET is_official = ? WHERE id = ?', (new_status, user_id))
            conn.commit()
            flash(
                f'Статус официальной галочки для {user["username"]} изменен! xd')
    return redirect(url_for('admin_panel'))


@app.route('/admin/toggle_ban/<int:user_id>')
@admin_required
def toggle_ban(user_id):
    if user_id == 1:
        flash('Нельзя забанить главного создателя!')
        return redirect(url_for('admin_panel'))
    with get_db() as conn:
        user = conn.execute(
            'SELECT * FROM users WHERE id = ?', (user_id,)).fetchone()
        if user:
            if user['id'] == session.get('user_id'):
                flash('Нельзя забанить самого себя!')
            else:
                new_status = 0 if user['is_banned'] else 1
                conn.execute(
                    'UPDATE users SET is_banned = ? WHERE id = ?', (new_status, user_id))
                conn.commit()
                flash(f'Статус блокировки для {user["username"]} изменен!')
    return redirect(url_for('admin_panel'))


@app.route('/admin/reject/<int:sub_id>')
@editor_required
def reject_submission(sub_id):
    with get_db() as conn:
        sub = conn.execute(
            'SELECT video_link FROM submissions WHERE id = ?', (sub_id,)).fetchone()
        if sub and sub['video_link']:
            delete_media_files(sub['video_link'])

        conn.execute(
            "UPDATE submissions SET status = 'rejected' WHERE id = ?", (sub_id,))
        conn.commit()
        flash('Заявка отклонена, а её файлы очищены.')
    return redirect(url_for('admin_panel'))


@app.route('/admin/delete_user/<int:user_id>')
@admin_required
def delete_user(user_id):
    if user_id == 1:
        flash('❌ Нельзя удалить главного создателя сайта!')
        return redirect(url_for('admin_panel'))
    if user_id == session.get('user_id'):
        flash('❌ Нельзя удалить собственный аккаунт!')
        return redirect(url_for('admin_panel'))

    with get_db() as conn:
        user = conn.execute(
            'SELECT username FROM users WHERE id = ?', (user_id,)).fetchone()
        if user:
            conn.execute('DELETE FROM users WHERE id = ?', (user_id,))
            conn.commit()
            flash(f'🗑️ Аккаунт {user["username"]} удален навсегда!')
    return redirect(url_for('admin_panel'))


@app.route('/article/<int:art_id>')
def article_detail(art_id):
    with get_db() as conn:
        art = conn.execute('''
            SELECT articles.*, 
                   users.is_official as author_is_official, 
                   users.avatar as author_avatar,
                   (SELECT COUNT(*) FROM likes WHERE likes.article_id = articles.id) as likes_count
            FROM articles 
            LEFT JOIN users ON articles.author = users.username 
            WHERE articles.id = ?
        ''', (art_id,)).fetchone()

        if not art:
            flash('Такая статья не найдена или была удалена.')
            return redirect(url_for('index'))

        comments = conn.execute('''
            SELECT comments.*, users.avatar as user_avatar, users.is_official as user_is_official,
                   users.is_admin as user_is_admin, users.is_editor as user_is_editor
            FROM comments
            LEFT JOIN users ON comments.user_id = users.id
            WHERE comments.article_id = ?
            ORDER BY comments.id ASC
        ''', (art_id,)).fetchall()

    art_dict = dict(art)
    media = parse_media_files(art['video_link'])
    art_dict['media_list'] = media
    art_dict['embed_video'] = media[0]['url'] if media else None
    art_dict['video_type'] = media[0]['type'] if media else None

    return render_template('article.html', article=art_dict, comments=comments)


@app.route('/article/<int:art_id>/comment', methods=['POST'])
@login_required
def add_comment(art_id):
    content = request.form.get('content', '').strip()
    if not content:
        flash('❌ Комментарий не может быть пустым!')
        return redirect(url_for('article_detail', art_id=art_id))

    if len(content) > 1000:
        flash('❌ Комментарий слишком длинный (максимум 1000 символов)!')
        return redirect(url_for('article_detail', art_id=art_id))

    now = datetime.now().strftime('%d.%m.%Y %H:%M')
    with get_db() as conn:
        conn.execute('''
            INSERT INTO comments (article_id, user_id, username, content, created_at)
            VALUES (?, ?, ?, ?, ?)
        ''', (art_id, session['user_id'], session['username'], content, now))
        conn.commit()

    flash('💬 Комментарий успешно добавлен! :3')
    return redirect(url_for('article_detail', art_id=art_id))


@app.route('/comment/delete/<int:com_id>')
@login_required
def delete_comment(com_id):
    with get_db() as conn:
        comment = conn.execute(
            'SELECT * FROM comments WHERE id = ?', (com_id,)).fetchone()
        if not comment:
            flash('Комментарий не найден.')
            return redirect(url_for('index'))

        user = conn.execute('SELECT * FROM users WHERE id = ?',
                            (session['user_id'],)).fetchone()
        is_privileged = user['is_admin'] or user['is_editor']

        if comment['user_id'] == session['user_id'] or is_privileged:
            conn.execute('DELETE FROM comments WHERE id = ?', (com_id,))
            conn.commit()
            flash('🗑️ Комментарий удален.')
            return redirect(url_for('article_detail', art_id=comment['article_id']))
        else:
            flash('❌ У вас нет прав на удаление этого комментария.')
            return redirect(url_for('article_detail', art_id=comment['article_id']))


@app.route('/admin/delete_article/<int:art_id>')
@editor_required
def delete_article(art_id):
    with get_db() as conn:
        art = conn.execute(
            'SELECT video_link FROM articles WHERE id = ?', (art_id,)).fetchone()
        if art and art['video_link']:
            delete_media_files(art['video_link'])

        conn.execute("DELETE FROM articles WHERE id = ?", (art_id,))
        conn.commit()
        flash('Статья удалена, а прикрепленные файлы стерты с диска!')
    return redirect(url_for('admin_panel'))


@app.route('/admin/edit_article/<int:art_id>', methods=['GET', 'POST'])
@editor_required
def edit_article(art_id):
    with get_db() as conn:
        article = conn.execute(
            'SELECT * FROM articles WHERE id = ?', (art_id,)).fetchone()

        if not article:
            flash('Статья не найдена.')
            return redirect(url_for('admin_panel'))

        if request.method == 'POST':
            title = request.form['title'].strip()
            tag = request.form['tag'].strip()
            content = request.form.get('content', '').strip()
            source_link = request.form.get('source_link', '').strip()
            remove_media = request.form.get('remove_media') == '1'

            if not session.get('is_admin') and not content:
                flash('❌ Редакторам обязательно нужно заполнять текст заметки!')
                return redirect(url_for('edit_article', art_id=art_id))

            if len(title) > 100:
                flash('❌ Заголовок слишком длинный! Максимум 100 символов.')
                return redirect(url_for('edit_article', art_id=art_id))
            if len(content) > 5000:
                flash('❌ Текст статьи слишком длинный! Максимум 5000 символов.')
                return redirect(url_for('edit_article', art_id=art_id))

            final_video_link = article['video_link']

            if remove_media:
                delete_media_files(final_video_link)
                final_video_link = ''

            video_files = request.files.getlist('video_file')
            saved_list = save_multiple_files(video_files, prefix="media")
            if saved_list == "nsfw_error":
                flash(
                    '❌ Ошибка безопасности: Загруженная картинка содержит запрещенный контент (18+)!')
                return redirect(url_for('edit_article', art_id=art_id))
            elif saved_list:
                existing = []
                if final_video_link:
                    try:
                        existing = json.loads(final_video_link)
                        if not isinstance(existing, list):
                            existing = [final_video_link]
                    except:
                        existing = [final_video_link]
                final_video_link = json.dumps(existing + saved_list)

            conn.execute('''
                UPDATE articles 
                SET title = ?, tag = ?, content = ?, source_link = ?, video_link = ?
                WHERE id = ?
            ''', (title, tag, content, source_link, final_video_link, art_id))
            conn.commit()

            flash('Статья успешно обновлена!')
            return redirect(url_for('admin_panel'))

    return render_template('edit_article.html', article=article)


@app.route('/api/like/<int:article_id>/<string:action_type>', methods=['POST'])
@login_required
def toggle_like(article_id, action_type):
    if action_type not in ['like', 'dislike']:
        return {'status': 'error', 'message': 'Неверный тип'}, 400

    user_id = session['user_id']
    with get_db() as conn:

        existing = conn.execute(
            'SELECT id, type FROM likes WHERE article_id = ? AND user_id = ?', (article_id, user_id)).fetchone()

        current_action = 'none'

        if existing:
            if existing['type'] == action_type:

                conn.execute('DELETE FROM likes WHERE id = ?',
                             (existing['id'],))
                current_action = 'none'
            else:

                conn.execute('UPDATE likes SET type = ? WHERE id = ?',
                             (action_type, existing['id']))
                current_action = action_type
        else:

            conn.execute('INSERT INTO likes (article_id, user_id, type) VALUES (?, ?, ?)',
                         (article_id, user_id, action_type))
            current_action = action_type

        conn.commit()

        likes = conn.execute(
            "SELECT COUNT(*) FROM likes WHERE article_id = ? AND type = 'like'", (article_id,)).fetchone()[0]
        dislikes = conn.execute(
            "SELECT COUNT(*) FROM likes WHERE article_id = ? AND type = 'dislike'", (article_id,)).fetchone()[0]

    return {'status': 'success', 'likes': likes, 'dislikes': dislikes, 'current_action': current_action}


BOT_API_SECRET = '100900'


@app.route('/api/twitch/report', methods=['POST'])
def api_receive_twitch_report():
    data = request.get_json(silent=True) or {}
    if data.get('secret') != BOT_API_SECRET:
        return {'status': 'error', 'message': 'Неверный ключ API'}, 403

    channel = str(data.get('channel', '')).strip()
    reporter = str(data.get('reporter', '')).strip()
    reason = str(data.get('reason', 'Без описания')).strip()
    stream_uptime = str(data.get('stream_uptime', 'Неизвестно')).strip()
    now = datetime.now().strftime('%d.%m.%Y %H:%M:%S')

    if not channel or not reporter:
        return {'status': 'error', 'message': 'Неполные данные'}, 400

    with get_db() as conn:
        conn.execute('''
            INSERT INTO twitch_reports (channel, reporter, reason, stream_uptime, created_at)
            VALUES (?, ?, ?, ?, ?)
        ''', (channel, reporter, reason, stream_uptime, now))
        conn.commit()

    return {'status': 'ok'}, 201


@app.route('/api/twitch/reports', methods=['GET'])
@editor_required
def api_get_twitch_reports():
    with get_db() as conn:
        rows = conn.execute(
            "SELECT * FROM twitch_reports WHERE is_resolved = 0 ORDER BY id DESC LIMIT 10"
        ).fetchall()
    return {'reports': [dict(r) for r in rows]}


@app.route('/api/twitch/report/resolve/<int:rep_id>', methods=['POST'])
@editor_required
def api_resolve_twitch_report(rep_id):
    with get_db() as conn:
        conn.execute(
            "UPDATE twitch_reports SET is_resolved = 1 WHERE id = ?", (rep_id,))
        conn.commit()
    return {'status': 'ok'}


if __name__ == '__main__':
    app.run(debug=True)
