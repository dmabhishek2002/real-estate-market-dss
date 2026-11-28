from flask import Flask, render_template, jsonify, request, session, redirect
import sqlite3
import os
import shutil
import secrets
from pathlib import Path
import math
from urllib.parse import urlsplit
from functools import wraps
from werkzeug.security import check_password_hash, generate_password_hash

app = Flask(__name__)

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DATABASE = os.environ.get("REAL_ESTATE_DB") or os.path.join(BASE_DIR, "database", "realestate.db")
BACKUP_DATABASE = os.path.join(BASE_DIR, "database", "realestate_backup.db")
os.makedirs(os.path.dirname(DATABASE), exist_ok=True)

# Secret key for admin login session
keyfile = Path(DATABASE).parent / ".session_key"
if not keyfile.exists():
    keyfile.write_text(secrets.token_hex(32))
app.secret_key = os.environ.get("SECRET_KEY") or keyfile.read_text().strip()
app.config.update(SESSION_COOKIE_HTTPONLY=True, SESSION_COOKIE_SAMESITE="Lax", MAX_CONTENT_LENGTH=8*1024*1024)


@app.before_request
def protect_browser_writes():
    if request.path.startswith('/api/') and request.method in ('POST','PATCH','PUT','DELETE'):
        payload = request.get_json(silent=True)
        if payload is not None and not isinstance(payload, dict):
            return jsonify(success=False,message='JSON request must be an object'),400
        origin=request.headers.get('Origin')
        if origin and urlsplit(origin).netloc != request.host:
            return jsonify(success=False,message='Cross-origin write denied'),403


class ClosingConnection(sqlite3.Connection):
    def __exit__(self, exc_type, exc_value, traceback):
        try:
            return super().__exit__(exc_type, exc_value, traceback)
        finally:
            self.close()


def get_db_connection():
    connection = sqlite3.connect(DATABASE, factory=ClosingConnection)
    connection.row_factory = sqlite3.Row
    return connection


def ensure_property_columns():
    """Add optional property contact fields without destroying existing data."""
    connection = get_db_connection()
    try:
        columns = {row[1] for row in connection.execute("PRAGMA table_info(properties)").fetchall()}

        if "owner_name" not in columns:
            connection.execute("ALTER TABLE properties ADD COLUMN owner_name TEXT")

        if "owner_contact" not in columns:
            connection.execute("ALTER TABLE properties ADD COLUMN owner_contact TEXT")

        connection.commit()
    finally:
        connection.close()


def prepare_database_from_backup():
    """
    Recover the committed database backup on fresh Render instances and
    restore missing location/property rows without replacing existing user data.
    """
    if not os.path.exists(DATABASE) and os.path.exists(BACKUP_DATABASE):
        shutil.copy2(BACKUP_DATABASE, DATABASE)

    if not os.path.exists(DATABASE) or not os.path.exists(BACKUP_DATABASE):
        return

    target = sqlite3.connect(DATABASE)
    source = sqlite3.connect(f"file:{BACKUP_DATABASE}?mode=ro", uri=True)

    try:
        source_tables = {
            row[0] for row in source.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'"
            ).fetchall()
        }
        target_tables = {
            row[0] for row in target.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'"
            ).fetchall()
        }

        # Parent tables are restored before child tables so location IDs remain valid.
        for table_name in ("districts", "taluks", "villages"):
            if table_name not in source_tables:
                continue

            if table_name not in target_tables:
                schema_row = source.execute(
                    "SELECT sql FROM sqlite_master WHERE type = 'table' AND name = ?",
                    (table_name,)
                ).fetchone()
                if schema_row and schema_row[0]:
                    target.execute(schema_row[0])
                    target_tables.add(table_name)

            if table_name not in target_tables:
                continue

            target_count = target.execute(
                f'SELECT COUNT(*) FROM "{table_name}"'
            ).fetchone()[0]
            source_count = source.execute(
                f'SELECT COUNT(*) FROM "{table_name}"'
            ).fetchone()[0]

            # Only backfill empty tables. Existing non-empty user data is preserved.
            if target_count == 0 and source_count > 0:
                target_columns = {
                    row[1] for row in target.execute(
                        f'PRAGMA table_info("{table_name}")'
                    ).fetchall()
                }
                source_columns = {
                    row[1] for row in source.execute(
                        f'PRAGMA table_info("{table_name}")'
                    ).fetchall()
                }
                common_columns = [
                    name for name in target_columns if name in source_columns
                ]
                if common_columns:
                    column_sql = ", ".join(f'"{name}"' for name in common_columns)
                    # SQLite cannot SELECT across separate connections directly,
                    # so copy rows using the shared column list.
                    rows = source.execute(
                        f'SELECT {column_sql} FROM "{table_name}"'
                    ).fetchall()
                    if rows:
                        placeholders = ", ".join("?" for _ in common_columns)
                        target.executemany(
                            f'INSERT OR IGNORE INTO "{table_name}" ({column_sql}) '
                            f'VALUES ({placeholders})',
                            rows
                        )

        target.commit()
    finally:
        source.close()
        target.close()



# final-security-v1
import time
from flask import abort

if os.environ.get("REALESTATE_PRODUCTION") == "1":
    if len(os.environ.get("SECRET_KEY", "")) < 32:
        raise RuntimeError("Set a strong SECRET_KEY for production.")
    if not os.environ.get("REAL_ESTATE_DB") or not Path(DATABASE).is_file():
        raise RuntimeError("Set REAL_ESTATE_DB to an existing persistent, initialized database.")
    app.config.update(SESSION_COOKIE_SECURE=True)

@app.before_request
def final_security_guard():
    if request.endpoint == 'static':
        name = request.view_args.get('filename', '').lower()
        if any(part.startswith('.') or '.bak' in part or '.before_' in part or part.endswith(('~', '.tmp', '.old')) for part in name.split('/')):
            abort(404)
    if request.path in ('/api/user/login', '/api/admin/login', '/api/user/register') and request.method == 'POST':
        now = int(time.time())
        key = request.path + '|' + (request.remote_addr or 'unknown')
        with get_db_connection() as c:
            c.execute('CREATE TABLE IF NOT EXISTS auth_attempts (bucket TEXT NOT NULL, stamp INTEGER NOT NULL)')
            c.execute('BEGIN IMMEDIATE')
            c.execute('DELETE FROM auth_attempts WHERE stamp<=?', (now-300,))
            count = c.execute('SELECT COUNT(*) FROM auth_attempts WHERE bucket=?', (key,)).fetchone()[0]
            if count >= 10:
                return jsonify(success=False, message='Too many attempts. Try again in five minutes.'), 429, {'Retry-After':'300'}
            c.execute('INSERT INTO auth_attempts VALUES (?,?)', (key,now))

@app.after_request
def final_security_headers(response):
    response.headers.setdefault('X-Content-Type-Options','nosniff')
    response.headers.setdefault('X-Frame-Options','SAMEORIGIN')
    response.headers.setdefault('Referrer-Policy','strict-origin-when-cross-origin')
    if request.path.startswith('/api/') and (session.get('user_logged_in') or session.get('admin_logged_in') or request.path.startswith(('/api/user/','/api/admin/'))):
        response.headers['Cache-Control']='no-store'
    return response

# Restore the location/property database before schema migrations run.
prepare_database_from_backup()


# Make the existing database compatible with owner/contact fields.
ensure_property_columns()


def ensure_user_table():
    """Create/migrate the user account table, including phone login support."""
    connection = get_db_connection()
    try:
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS users (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL,
                email TEXT NOT NULL UNIQUE,
                password_hash TEXT NOT NULL,
                phone TEXT,
                created_at TEXT DEFAULT CURRENT_TIMESTAMP
            )
            """
        )

        columns = {
            row[1]
            for row in connection.execute("PRAGMA table_info(users)").fetchall()
        }
        if "phone" not in columns:
            connection.execute("ALTER TABLE users ADD COLUMN phone TEXT")

        connection.commit()
    finally:
        connection.close()


def user_logged_in():
    return bool(session.get("user_logged_in"))


def user_or_admin_required(function):
    @wraps(function)
    def decorated_function(*args, **kwargs):
        if session.get("admin_logged_in") or session.get("user_logged_in"):
            return function(*args, **kwargs)
        return jsonify({
            "success": False,
            "authenticated": False,
            "message": "Please sign in to search properties."
        }), 401
    return decorated_function


ensure_user_table()


def ensure_admin_table():
    """Create the admin account table and ensure a default admin account exists."""
    connection = get_db_connection()
    try:
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS admins (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                username TEXT NOT NULL UNIQUE,
                password_hash TEXT NOT NULL,
                created_at TEXT DEFAULT CURRENT_TIMESTAMP
            )
            """
        )

        existing = connection.execute(
            "SELECT id FROM admins WHERE username = ?",
            ("admin",)
        ).fetchone()

        if not existing:
            connection.execute(
                """
                INSERT INTO admins (username, password_hash)
                VALUES (?, ?)
                """,
                ("admin", generate_password_hash(os.environ.get("REALESTATE_ADMIN_PASSWORD") or secrets.token_urlsafe(24)))
            )

        # An explicitly configured production password overrides the seeded admin hash.
        # The password is supplied by the hosting environment, never stored in source.
        reset_password = os.environ.get("REALESTATE_ADMIN_PASSWORD_RESET") if os.environ.get("REALESTATE_PRODUCTION") == "1" else None
        if reset_password:
            if len(reset_password) < 12:
                raise RuntimeError("Admin reset password must contain at least 12 characters.")
            current = connection.execute("SELECT password_hash FROM admins WHERE username = ?", ("admin",)).fetchone()
            if not check_password_hash(current["password_hash"], reset_password):
                connection.execute("UPDATE admins SET password_hash = ? WHERE username = ?", (generate_password_hash(reset_password), "admin"))

        connection.commit()
    finally:
        connection.close()


ensure_admin_table()


def ensure_optional_property_columns():
    """Make the local properties table compatible with seeded listings."""
    connection = get_db_connection()
    try:
        columns = {
            row[1]
            for row in connection.execute(
                "PRAGMA table_info(properties)"
            ).fetchall()
        }

        if "source" not in columns:
            connection.execute(
                "ALTER TABLE properties ADD COLUMN source TEXT"
            )

        if "description" not in columns:
            connection.execute(
                "ALTER TABLE properties ADD COLUMN description TEXT"
            )

        connection.commit()
    finally:
        connection.close()


ensure_optional_property_columns()

# Keep source provenance instead of stripping demonstration labels.
with get_db_connection() as con:
    con.execute("UPDATE properties SET source='Example inventory', owner_name=NULL, owner_contact=NULL WHERE source IS NULL OR lower(source) IN ('karnataka inventory','demo inventory','demo','demo data','illustrative karnataka inventory')")


# ============================================================
# ADMIN LOGIN PROTECTION
# ============================================================

def admin_required(function):

    @wraps(function)
    def decorated_function(*args, **kwargs):

        if not session.get("admin_logged_in"):
            if request.path.startswith("/api/"):
                return jsonify(success=False,message="Administrator access required"), 403
            return redirect("/admin/login")

        return function(*args, **kwargs)

    return decorated_function


# ============================================================
# PUBLIC HOME PAGE
# ============================================================

@app.route("/")
def home():
    return render_template("index.html")


# ============================================================
# USER LOGIN / REGISTRATION
# ============================================================

@app.route("/login")
def user_login_page():
    if session.get("user_logged_in"):
        return redirect("/")
    return render_template("login.html")


@app.route("/api/user/register", methods=["POST"])
def user_register_api():
    data = request.get_json(silent=True) or {}

    name = str(data.get("name", "")).strip()
    email = str(data.get("email", "")).strip().lower()
    password = str(data.get("password", ""))
    # Phone number is optional; user authentication uses email and password only.
    phone = str(data.get("phone", "")).strip() or None

    if not name or not email or not password:
        return jsonify({
            "success": False,
            "message": "Name, email and password are required."
        }), 400

    if len(name) < 2:
        return jsonify({
            "success": False,
            "message": "Please enter your full name."
        }), 400

    if "@" not in email or "." not in email.split("@")[-1]:
        return jsonify({
            "success": False,
            "message": "Please enter a valid email address."
        }), 400

    if len(password) < 8:
        return jsonify({
            "success": False,
            "message": "Password must contain at least 8 characters."
        }), 400

    connection = get_db_connection()
    try:
        existing_email = connection.execute(
            "SELECT id FROM users WHERE email = ?",
            (email,)
        ).fetchone()

        if existing_email:
            return jsonify({
                "success": False,
                "message": "An account with this email already exists."
            }), 409

        if phone:
            existing_phone = connection.execute(
                "SELECT id FROM users WHERE phone = ?",
                (phone,)
            ).fetchone()

            if existing_phone:
                return jsonify({
                    "success": False,
                    "message": "An account with this phone number already exists."
                }), 409

        cursor = connection.execute(
            """
            INSERT INTO users (name, email, password_hash, phone)
            VALUES (?, ?, ?, ?)
            """,
            (name, email, generate_password_hash(password), phone)
        )
        connection.commit()

        session.clear()
        session["user_logged_in"] = True
        session["user_id"] = cursor.lastrowid
        session["user_name"] = name
        session["user_email"] = email
        session["user_phone"] = phone

        return jsonify({
            "success": True,
            "message": "Account created successfully.",
            "user": {"name": name, "email": email, "phone": phone}
        })

    except sqlite3.Error as error:
        connection.rollback()
        return jsonify({
            "success": False,
            "message": "Database operation failed"
        }), 500
    finally:
        connection.close()


@app.route("/api/user/login", methods=["POST"])
def user_login_api():
    data = request.get_json(silent=True) or {}

    email = str(data.get("email", "")).strip().lower()
    password = str(data.get("password", ""))

    if not email or not password:
        return jsonify({
            "success": False,
            "message": "Email and password are required."
        }), 400

    connection = get_db_connection()
    try:
        user = connection.execute(
            """
            SELECT id, name, email, password_hash, phone
            FROM users
            WHERE email = ?
            """,
            (email,)
        ).fetchone()
    finally:
        connection.close()

    if not user or not check_password_hash(user["password_hash"], password):
        return jsonify({
            "success": False,
            "message": "Invalid email or password."
        }), 401

    session.clear()
    session["user_logged_in"] = True
    session["user_id"] = user["id"]
    session["user_name"] = user["name"]
    session["user_email"] = user["email"]
    session["user_phone"] = user["phone"] if "phone" in user.keys() else None

    return jsonify({
        "success": True,
        "message": "Sign in successful.",
        "user": {
            "name": user["name"],
            "email": user["email"],
            "phone": user["phone"] if "phone" in user.keys() else None
        }
    })


@app.route("/api/user/me")
def user_me_api():
    if session.get("user_logged_in"):
        return jsonify({
            "authenticated": True,
            "user": {
                "name": session.get("user_name", ""),
                "email": session.get("user_email", ""),
                "phone": session.get("user_phone", "")
            }
        })

    if session.get("admin_logged_in"):
        return jsonify({
            "authenticated": True,
            "admin": True,
            "user": {
                "name": session.get("admin_username", "Admin"),
                "email": ""
            }
        })

    return jsonify({"authenticated": False})


@app.route("/api/user/logout", methods=["POST"])
def user_logout_api():
    session.clear()
    return jsonify({"success": True, "message": "Signed out."})


# ============================================================
# ADMIN LOGIN PAGE
# ============================================================

@app.route("/admin/login")
def admin_login():

    if session.get("admin_logged_in"):
        return redirect("/admin")

    return render_template("login.html")


# ============================================================
# ADMIN LOGIN API
# ============================================================

@app.route("/api/admin/login", methods=["POST"])
def admin_login_api():

    data = request.get_json(silent=True) or {}

    username = str(data.get("username") or "").strip()
    password = str(data.get("password") or "")

    if not username or not password:

        return jsonify({
            "success": False,
            "message": "Username and password are required."
        }), 400


    connection = get_db_connection()

    admin = connection.execute("""
        SELECT id, username, password_hash
        FROM admins
        WHERE username = ?
    """, (username,)).fetchone()

    connection.close()


    if admin and check_password_hash(
        admin["password_hash"],
        password
    ):

        session.clear()
        session["admin_logged_in"] = True
        session["admin_id"] = admin["id"]
        session["admin_username"] = admin["username"]

        return jsonify({
            "success": True,
            "message": "Login successful."
        })


    return jsonify({
        "success": False,
        "message": "Invalid username or password."
    }), 401


# ============================================================
# ADMIN LOGOUT
# ============================================================

@app.route("/admin/logout")
def admin_logout():

    session.clear()

    return redirect("/admin/login")


# ============================================================
# ADMIN DASHBOARD
# ============================================================

@app.route("/admin")
@admin_required
def admin():

    return render_template("admin.html")


# ============================================================
# DISTRICTS
# ============================================================

@app.route("/api/districts")
def get_districts():

    connection = get_db_connection()

    districts = connection.execute("""
        SELECT id, name
        FROM districts
        ORDER BY name
    """).fetchall()

    connection.close()

    return jsonify([
        {
            "id": district["id"],
            "name": district["name"]
        }
        for district in districts
    ])


# ============================================================
# TALUKS
# ============================================================

@app.route("/api/taluks/<int:district_id>")
def get_taluks(district_id):

    connection = get_db_connection()

    taluks = connection.execute("""
        SELECT id, name
        FROM taluks
        WHERE district_id = ?
        ORDER BY name
    """, (district_id,)).fetchall()

    connection.close()

    return jsonify([
        {
            "id": taluk["id"],
            "name": taluk["name"]
        }
        for taluk in taluks
    ])


# ============================================================
# VILLAGES
# ============================================================

@app.route("/api/villages/<int:taluk_id>")
def get_villages(taluk_id):

    connection = get_db_connection()

    villages = connection.execute("""
        SELECT id, name
        FROM villages
        WHERE taluk_id = ?
        ORDER BY name
    """, (taluk_id,)).fetchall()

    connection.close()

    return jsonify([
        {
            "id": village["id"],
            "name": village["name"]
        }
        for village in villages
    ])


# ============================================================
# ADD PROPERTY
# ============================================================

@app.route("/api/properties", methods=["POST"])
@admin_required
def add_property():

    data = request.get_json(silent=True) or {}

    district_id = data.get("district")
    taluk_id = data.get("taluk")
    village_id = data.get("village")

    title = str(data.get("title") or "").strip()
    property_type = data.get("propertyType")
    if property_type not in ("Agricultural Land", "Plot", "House", "Apartment", "Villa", "Commercial"):
        return jsonify(success=False,message="Select a supported property category"),400
    if not title or len(title)>120:
        return jsonify(success=False,message="Enter a property title of 1–120 characters"),400
    bhk = data.get("bhk")
    area_sqft = data.get("area")
    price = data.get("price")
    source = str(data.get("source") or "").strip()[:180]
    if not source or data.get("authorized") is not True:
        return jsonify(success=False,message="Source and publishing authorization required"),400
    if source.lower() in ("example inventory","demo inventory","karnataka inventory","search scenario","demo","demo data","illustrative karnataka inventory"):
        return jsonify(success=False,message="Provide the actual source reference"),400
    owner_name = data.get("ownerName") or data.get("owner_name")
    owner_contact = data.get("ownerContact") or data.get("owner_contact")


    if not district_id:

        return jsonify({
            "success": False,
            "message": "District is required."
        }), 400


    if not taluk_id:

        return jsonify({
            "success": False,
            "message": "Taluk is required."
        }), 400


    if not title:

        return jsonify({
            "success": False,
            "message": "Property title is required."
        }), 400


    if not property_type:

        return jsonify({
            "success": False,
            "message": "Property type is required."
        }), 400


    if not area_sqft or not price:

        return jsonify({
            "success": False,
            "message": "Area and price are required."
        }), 400


    try:

        district_id = int(district_id)
        taluk_id = int(taluk_id)
        village_id = int(village_id) if village_id else None
        bhk = int(bhk) if bhk not in (None, "") else None
        if bhk is not None and not 0 <= bhk <= 20:
            raise ValueError("Invalid BHK")
        area_sqft = float(area_sqft)
        price = float(price)

        if not math.isfinite(area_sqft) or not math.isfinite(price) or not 0 < area_sqft <= 1e12 or not 0 < price <= 1e12:

            return jsonify({
                "success": False,
                "message": "Area and price must be greater than zero."
            }), 400

        price_per_sqft = price / area_sqft

    except (ValueError, TypeError, OverflowError):

        return jsonify({
            "success": False,
            "message": "Invalid area or price."
        }), 400


    connection = get_db_connection()

    try:

        if not connection.execute('SELECT 1 FROM taluks WHERE id=? AND district_id=?',(taluk_id,district_id)).fetchone():
            return jsonify(success=False,message="Invalid district and taluk"),400
        if village_id and not connection.execute('SELECT 1 FROM villages WHERE id=? AND taluk_id=?',(village_id,taluk_id)).fetchone():
            return jsonify(success=False,message="Invalid village"),400
        cursor = connection.execute("""
            INSERT INTO properties (
                district_id,
                taluk_id,
                village_id,
                title,
                property_type,
                bhk,
                area_sqft,
            price,
            price_per_sqft,
            source,
            owner_name,
            owner_contact
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, (
            district_id,
            taluk_id,
            village_id if village_id else None,
            title,
            property_type,
            bhk if bhk else None,
            area_sqft,
            price,
            price_per_sqft,
            source,
            str(owner_name).strip() if owner_name else None,
            str(owner_contact).strip() if owner_contact else None
        ))

        connection.commit()

        property_id = cursor.lastrowid

        return jsonify({
            "success": True,
            "message": "Property saved successfully.",
            "property_id": property_id
        })


    except sqlite3.Error as error:

        connection.rollback()

        return jsonify({
            "success": False,
            "message": "Database operation failed"
        }), 500


    finally:

        connection.close()


# ============================================================
# SEARCH PROPERTIES
# ============================================================

@app.route("/api/properties", methods=["GET"])
def get_properties():
    # Property browsing/search is public; only property creation and admin actions require login.

    district_id = request.args.get("district")
    taluk_id = request.args.get("taluk")
    village_id = request.args.get("village")
    property_type = request.args.get("propertyType")
    bhk = request.args.get("bhk")
    budget = request.args.get("budget")

    try:
        page = max(int(request.args.get("page", 1)), 1)
    except (TypeError, ValueError):
        page = 1

    try:
        page_size = int(request.args.get("page_size", 100))
    except (TypeError, ValueError):
        page_size = 100

    page_size = min(max(page_size, 1), 100)

    connection = get_db_connection()

    try:
        base_from = """
            FROM properties p

            LEFT JOIN districts d
                ON p.district_id = d.id

            LEFT JOIN taluks t
                ON p.taluk_id = t.id

            LEFT JOIN villages v
                ON p.village_id = v.id

            WHERE 1 = 1
        """

        parameters = []

        if district_id:
            base_from += " AND p.district_id = ?"
            parameters.append(district_id)

        if taluk_id:
            base_from += " AND p.taluk_id = ?"
            parameters.append(taluk_id)

        if village_id:
            base_from += " AND p.village_id = ?"
            parameters.append(village_id)

        if property_type:
            # Case-insensitive property-type filtering so House/house,
            # Apartment/apartment, Plot/plot, etc. all match.
            base_from += " AND LOWER(TRIM(p.property_type)) LIKE LOWER(TRIM(?))"
            parameters.append("%" + property_type.strip() + "%")

        if bhk:
            # BHK values are stored as text in some datasets and numeric in
            # others; text normalization keeps the filter consistent.
            base_from += " AND CAST(p.bhk AS INTEGER) = CAST(? AS INTEGER)"
            parameters.append(bhk)

        if budget:
            try:
                budget_value = float(budget)
                base_from += " AND p.price <= ?"
                parameters.append(budget_value)
            except ValueError:
                pass

        total = connection.execute(
            "SELECT COUNT(*) " + base_from,
            parameters
        ).fetchone()[0]

        total_pages = max(
            (total + page_size - 1) // page_size,
            1
        )

        if page > total_pages:
            page = total_pages

        offset = (page - 1) * page_size

        statistics = connection.execute(
            """
            SELECT
                AVG(p.price) AS average_price,
                AVG(p.price_per_sqft) AS average_price_per_sqft,
                MIN(p.price) AS minimum_price,
                MAX(p.price) AS maximum_price
            """ + base_from,
            parameters
        ).fetchone()

        property_type_rows = connection.execute(
            """
            SELECT
                COALESCE(p.property_type, 'Unknown') AS label,
                COUNT(*) AS value
            """ + base_from + """
            GROUP BY COALESCE(p.property_type, 'Unknown')
            ORDER BY value DESC, label ASC
            """,
            parameters
        ).fetchall()

        district_rows = connection.execute(
            """
            SELECT
                COALESCE(d.name, 'Unknown') AS label,
                COUNT(*) AS value
            """ + base_from + """
            GROUP BY COALESCE(d.name, 'Unknown')
            ORDER BY value DESC, label ASC
            """,
            parameters
        ).fetchall()

        # District-wise property-type mix for the market intelligence view.
        # Plot, site and land are grouped together so the chart remains readable.
        district_type_rows = connection.execute(
            """
            SELECT
                COALESCE(d.name, 'Unknown') AS district,
                CASE
                    WHEN LOWER(TRIM(COALESCE(p.property_type, ''))) = 'house'
                        THEN 'House'
                    WHEN LOWER(TRIM(COALESCE(p.property_type, ''))) = 'apartment'
                        THEN 'Apartment'
                    WHEN LOWER(TRIM(COALESCE(p.property_type, ''))) = 'villa'
                        THEN 'Villa'
                    WHEN LOWER(TRIM(COALESCE(p.property_type, ''))) IN ('plot', 'site', 'land')
                        THEN 'Plot / Site'
                    ELSE 'Other'
                END AS property_type,
                COUNT(*) AS value
            """ + base_from + """
            GROUP BY
                COALESCE(d.name, 'Unknown'),
                CASE
                    WHEN LOWER(TRIM(COALESCE(p.property_type, ''))) = 'house'
                        THEN 'House'
                    WHEN LOWER(TRIM(COALESCE(p.property_type, ''))) = 'apartment'
                        THEN 'Apartment'
                    WHEN LOWER(TRIM(COALESCE(p.property_type, ''))) = 'villa'
                        THEN 'Villa'
                    WHEN LOWER(TRIM(COALESCE(p.property_type, ''))) IN ('plot', 'site', 'land')
                        THEN 'Plot / Site'
                    ELSE 'Other'
                END
            ORDER BY district ASC, property_type ASC
            """,
            parameters
        ).fetchall()

        district_type_map = {}
        key_map = {
            'House': 'house',
            'Apartment': 'apartment',
            'Villa': 'villa',
            'Plot / Site': 'plot_site',
            'Other': 'other'
        }

        for row in district_type_rows:
            district_name = row['district']
            district_type_map.setdefault(district_name, {
                'district': district_name,
                'house': 0,
                'apartment': 0,
                'villa': 0,
                'plot_site': 0,
                'other': 0,
                'total': 0
            })
            key = key_map.get(row['property_type'], 'other')
            count = int(row['value'] or 0)
            district_type_map[district_name][key] += count
            district_type_map[district_name]['total'] += count

        district_property_mix = sorted(
            district_type_map.values(),
            key=lambda item: (-item['total'], item['district'].lower())
        )

        bhk_rows = connection.execute(
            """
            SELECT
                CAST(p.bhk AS TEXT) AS label,
                COUNT(*) AS value
            """ + base_from + """
            AND p.bhk IS NOT NULL
            AND TRIM(CAST(p.bhk AS TEXT)) <> ''
            GROUP BY p.bhk
            ORDER BY
                CASE
                    WHEN CAST(p.bhk AS TEXT) GLOB '[0-9]*'
                    THEN CAST(p.bhk AS INTEGER)
                    ELSE 999999
                END,
                label ASC
            """,
            parameters
        ).fetchall()

        price_analysis_rows = connection.execute(
            """
            SELECT
                p.id,
                p.title,
                p.property_type,
                p.price,
                p.price_per_sqft,
                COALESCE(d.name, 'Karnataka') AS district,
                COALESCE(t.name, '—') AS taluk,
                COALESCE(v.name, '—') AS village
            """ + base_from + """
            ORDER BY p.price ASC
            LIMIT 20
            """,
            parameters
        ).fetchall()

        # Balanced listing order: when the user does not filter by type, interleave
        # property categories so the first pages contain houses, apartments, villas
        # and plots instead of being dominated by one low-price category.
        results_rows = connection.execute(
            """
            WITH filtered AS (
                SELECT
                    p.id,
                    p.title,
                    p.property_type,
                    p.bhk,
                    p.area_sqft,
                    p.price,
                    p.price_per_sqft,
                    p.owner_name,
                    p.owner_contact,
                    p.source,
                    d.name AS district,
                    t.name AS taluk,
                    v.name AS village,
                    ROW_NUMBER() OVER (
                        PARTITION BY LOWER(TRIM(COALESCE(p.property_type, 'Unknown')))
                        ORDER BY p.price ASC, p.id ASC
                    ) AS type_rank
                """ + base_from + """
            )
            SELECT
                id,
                title,
                property_type,
                bhk,
                area_sqft,
                price,
                price_per_sqft,
                owner_name,
                owner_contact,
                source,
                district,
                taluk,
                village
            FROM filtered
            ORDER BY
                type_rank ASC,
                CASE LOWER(TRIM(COALESCE(property_type, 'Unknown')))
                    WHEN 'house' THEN 0
                    WHEN 'apartment' THEN 1
                    WHEN 'villa' THEN 2
                    WHEN 'plot' THEN 3
                    WHEN 'site' THEN 4
                    WHEN 'land' THEN 5
                    ELSE 6
                END,
                price ASC,
                id ASC
            LIMIT ? OFFSET ?
            """,
            parameters + [page_size, offset]
        ).fetchall()

        results = []

        for property_data in results_rows:
            price_per_sqft = property_data["price_per_sqft"]

            if price_per_sqft is not None:
                price_per_sqft = round(price_per_sqft)

            results.append({
                "id": property_data["id"],
                "title": property_data["title"],
                "property_type": property_data["property_type"],
                "bhk": property_data["bhk"],
                "area_sqft": property_data["area_sqft"],
                "price": property_data["price"],
                "price_per_sqft": price_per_sqft,
                "source": property_data["source"],
                "owner_name": property_data["owner_name"] if property_data["source"] != "Example inventory" and (session.get("user_logged_in") or session.get("admin_logged_in")) else None,
                "owner_contact": property_data["owner_contact"] if property_data["source"] != "Example inventory" and (session.get("user_logged_in") or session.get("admin_logged_in")) else None,
                "district": property_data["district"] or "Karnataka",
                "taluk": property_data["taluk"] or "—",
                "village": property_data["village"] or "—"
            })

        price_analysis = []

        for property_data in price_analysis_rows:
            psf = property_data["price_per_sqft"]

            if psf is not None:
                psf = round(psf)

            price_analysis.append({
                "id": property_data["id"],
                "title": property_data["title"],
                "property_type": property_data["property_type"],
                "price": property_data["price"],
                "price_per_sqft": psf,
                "district": property_data["district"],
                "taluk": property_data["taluk"],
                "village": property_data["village"]
            })

        analytics = {
            "total": total,
            "average_price": statistics["average_price"] or 0,
            "average_price_per_sqft": statistics["average_price_per_sqft"] or 0,
            "minimum_price": statistics["minimum_price"] or 0,
            "maximum_price": statistics["maximum_price"] or 0,
            "property_types": [
                {
                    "label": row["label"],
                    "value": row["value"]
                }
                for row in property_type_rows
            ],
            "districts": [
                {
                    "label": row["label"],
                    "value": row["value"]
                }
                for row in district_rows
            ],
            "district_property_mix": district_property_mix,
            "bhk": [
                {
                    "label": f'{row["label"]} BHK',
                    "value": row["value"]
                }
                for row in bhk_rows
            ],
            "price_analysis": price_analysis
        }

        return jsonify({
            "results": results,
            "pagination": {
                "page": page,
                "page_size": page_size,
                "total": total,
                "total_pages": total_pages
            },
            "analytics": analytics
        })

    finally:
        connection.close()


# ============================================================
# UPDATE PROPERTY OWNER / CONTACT
# ============================================================

@app.route("/api/properties/<int:property_id>/contact", methods=["PUT", "PATCH"])
@admin_required
def update_property_contact(property_id):

    data = request.get_json(silent=True) or {}

    owner_name = data.get("ownerName") or data.get("owner_name")
    owner_contact = data.get("ownerContact") or data.get("owner_contact")

    connection = get_db_connection()

    try:
        cursor = connection.execute(
            """
            UPDATE properties
            SET owner_name = ?, owner_contact = ?
            WHERE id = ?
            """,
            (
                str(owner_name).strip() if owner_name else None,
                str(owner_contact).strip() if owner_contact else None,
                property_id
            )
        )

        if cursor.rowcount == 0:
            return jsonify({
                "success": False,
                "message": "Property not found."
            }), 404

        connection.commit()

        return jsonify({
            "success": True,
            "message": "Owner details updated successfully."
        })

    except sqlite3.Error as error:
        connection.rollback()
        return jsonify({
            "success": False,
            "message": "Database operation failed"
        }), 500

    finally:
        connection.close()


# ============================================================
# START FLASK
# ============================================================

from upgrade import install
install(app, get_db_connection)
from shortlist_workspace import install_shortlist_workspace
install_shortlist_workspace(app, get_db_connection)

if __name__ == "__main__":

    app.run(host="127.0.0.1", port=int(os.environ.get("PORT", "5000")), debug=False)