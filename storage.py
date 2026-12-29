"""File storage for uploads and generated PDFs.

Two interchangeable backends behind one small interface:

* ``LocalStorage`` - files under ``DATA_DIR`` (local dev, PythonAnywhere).
* ``DbStorage``    - files as blobs in the app database (Turso). Needs no
  extra account or card; fine for tens of MB (free hosts such as Render have
  an ephemeral disk, so files must live outside it).
* ``R2Storage``    - Cloudflare R2 through its S3-compatible API (optional;
  R2 asks for a card even on the free plan).

Everything is addressed by a *key* such as ``pdfs/umum-2026-11-23.pdf`` or
``uploads/<slug>_cover_x.jpg``.  The database used to store absolute disk
paths; ``key_for()`` turns those legacy values into keys so an old database
keeps working without a rewrite.

Select the backend with ``DEVO_STORAGE=local`` (default), ``db`` or ``r2``.
R2 needs R2_ACCOUNT_ID, R2_ACCESS_KEY_ID, R2_SECRET_ACCESS_KEY, R2_BUCKET.
"""
import mimetypes
import os
import shutil
import tempfile
from contextlib import contextmanager

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DATA_DIR = os.environ.get("DEVO_DATA_DIR") or os.path.join(BASE_DIR, "data")


def key_for(value):
    """Normalise a stored value (legacy absolute path or key) into a key."""
    if not value:
        return None
    value = str(value).replace("\\", "/")
    marker = "/data/"
    if value.startswith("/") or ":" in value[:3]:
        idx = value.rfind(marker)
        if idx != -1:
            return value[idx + len(marker):]
        return os.path.basename(value)
    return value.lstrip("/")


def _guess_type(key, content_type=None):
    return content_type or mimetypes.guess_type(key)[0] or "application/octet-stream"


class LocalStorage:
    name = "local"

    def __init__(self, root=DATA_DIR):
        self.root = root
        os.makedirs(root, exist_ok=True)

    def _path(self, key):
        key = key_for(key)
        path = os.path.normpath(os.path.join(self.root, key))
        if not path.startswith(os.path.normpath(self.root) + os.sep):
            raise ValueError("storage key escapes the data directory")
        return path

    def put_bytes(self, key, data, content_type=None):
        path = self._path(key)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        temporary = path + ".tmp"
        try:
            with open(temporary, "wb") as f:
                f.write(data)
            os.replace(temporary, path)  # never leave a half-written file
        finally:
            if os.path.exists(temporary):
                os.remove(temporary)

    def get_bytes(self, key):
        with open(self._path(key), "rb") as f:
            return f.read()

    def exists(self, key):
        return bool(key) and os.path.isfile(self._path(key))

    def delete(self, key):
        if not key:
            return
        try:
            os.remove(self._path(key))
        except OSError:
            pass

    @contextmanager
    def local_copy(self, key):
        """A real file path to read from (for reportlab, image libs)."""
        yield self._path(key)

    def content_type(self, key):
        return _guess_type(key)


class _TempCopyMixin:
    @contextmanager
    def local_copy(self, key):
        """Fetch to a temp file; removed afterwards."""
        directory = tempfile.mkdtemp(prefix="devo-")
        path = os.path.join(directory, os.path.basename(key_for(key)))
        try:
            with open(path, "wb") as f:
                f.write(self.get_bytes(key))
            yield path
        finally:
            shutil.rmtree(directory, ignore_errors=True)

    def content_type(self, key):
        return _guess_type(key)


class DbStorage(_TempCopyMixin):
    name = "db"

    def __init__(self, connect):
        self._connect = connect
        with self._connect() as conn:
            conn.execute(
                "CREATE TABLE IF NOT EXISTS files ("
                "key TEXT PRIMARY KEY, content BLOB NOT NULL, "
                "content_type TEXT, size INTEGER)")

    def put_bytes(self, key, data, content_type=None):
        key = key_for(key)
        with self._connect() as conn:
            conn.execute(
                "INSERT OR REPLACE INTO files (key, content, content_type, size) VALUES (?, ?, ?, ?)",
                (key, bytes(data), _guess_type(key, content_type), len(data)))

    def get_bytes(self, key):
        with self._connect() as conn:
            row = conn.execute("SELECT content FROM files WHERE key = ?", (key_for(key),)).fetchone()
        if row is None:
            raise FileNotFoundError(key)
        return bytes(row["content"])

    def exists(self, key):
        if not key:
            return False
        with self._connect() as conn:
            return conn.execute("SELECT 1 FROM files WHERE key = ?", (key_for(key),)).fetchone() is not None

    def delete(self, key):
        if not key:
            return
        with self._connect() as conn:
            conn.execute("DELETE FROM files WHERE key = ?", (key_for(key),))


class R2Storage(_TempCopyMixin):
    name = "r2"

    def __init__(self, bucket, endpoint_url, access_key, secret_key):
        import boto3  # imported lazily so local dev needs no boto3
        self.bucket = bucket
        self.client = boto3.client(
            "s3", endpoint_url=endpoint_url, region_name="auto",
            aws_access_key_id=access_key, aws_secret_access_key=secret_key,
        )

    def put_bytes(self, key, data, content_type=None):
        self.client.put_object(
            Bucket=self.bucket, Key=key_for(key), Body=data,
            ContentType=_guess_type(key, content_type),
        )

    def get_bytes(self, key):
        return self.client.get_object(Bucket=self.bucket, Key=key_for(key))["Body"].read()

    def exists(self, key):
        if not key:
            return False
        try:
            self.client.head_object(Bucket=self.bucket, Key=key_for(key))
            return True
        except Exception:
            return False

    def delete(self, key):
        if not key:
            return
        try:
            self.client.delete_object(Bucket=self.bucket, Key=key_for(key))
        except Exception:
            pass


def _build():
    mode = os.environ.get("DEVO_STORAGE", "local").lower()
    if mode == "r2":
        account = os.environ["R2_ACCOUNT_ID"]
        return R2Storage(
            bucket=os.environ["R2_BUCKET"],
            endpoint_url=f"https://{account}.r2.cloudflarestorage.com",
            access_key=os.environ["R2_ACCESS_KEY_ID"],
            secret_key=os.environ["R2_SECRET_ACCESS_KEY"],
        )
    if mode == "db":
        import dbconn  # no import of db.py here: avoids a cycle
        return DbStorage(lambda: dbconn.connect(os.path.join(DATA_DIR, "devo.db")))
    return LocalStorage()


store = _build()
