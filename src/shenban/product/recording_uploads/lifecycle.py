import logging
import sqlite3
from threading import Event

from shenban.product.access import ProductAccess
from shenban.product.errors import ProductError
from shenban.product.recording_uploads.deletion import dispose, unlink_record
from shenban.product.recording_uploads.schema import transaction
from shenban.product.recording_uploads.worker import process
from shenban.product.recordings.files import open_audio, storage_root
from shenban.product.recordings.repository import load_recording


def clean(access: ProductAccess) -> None:
    with transaction(access.settings, write=True) as connection:
        now = access.clock().timestamp()
        connection.execute(
            "DELETE FROM recording_upload_objects WHERE upload_id IN "
            "(SELECT upload_id FROM recording_uploads WHERE expires_at<=? "
            "AND state IN ('reserved','uploaded','queued'))",
            (now,),
        )
        connection.execute(
            "UPDATE recording_processing_jobs SET status='failed',error_code='RESOURCE_EXPIRED',"
            "revision=revision+1,updated_at=?,lease_id=NULL,lease_until=NULL WHERE status IN ('queued','running') "
            "AND upload_id IN (SELECT upload_id FROM recording_uploads WHERE expires_at<=?)",
            (now, now),
        )
        connection.execute(
            "UPDATE recording_uploads SET state='expired' WHERE expires_at<=? "
            "AND state IN ('reserved','uploaded','queued')",
            (now,),
        )
        rows = connection.execute(
            "SELECT r.recording_id FROM product_recordings r JOIN recording_processing_jobs j "
            "ON r.recording_id=j.recording_id WHERE r.retention_until<=? AND r.status='ready'",
            (now,),
        ).fetchall()
        for row in rows:
            connection.execute(
                "UPDATE product_recordings SET status='deleted',revision=revision+1,deleted_at=? WHERE recording_id=?",
                (now, row[0]),
            )
            connection.execute("INSERT OR IGNORE INTO recording_file_cleanup VALUES (?)", (row[0],))
        pending = [
            str(row[0])
            for row in connection.execute(
                "SELECT r.recording_id FROM recording_file_cleanup f JOIN product_recordings r USING(recording_id) "
                "WHERE r.retention_until<=?",
                (now,),
            )
        ]
        abandoned = connection.execute(
            "SELECT i.recording_id FROM recording_publish_intents i "
            "JOIN recording_processing_jobs j USING(recording_id) "
            "LEFT JOIN product_recordings r USING(recording_id) WHERE r.recording_id IS NULL "
            "AND j.status IN ('failed','cancelled') LIMIT 64"
        ).fetchall()
        for (identifier,) in abandoned:
            try:
                audio = open_audio(storage_root(access.settings) / f"{identifier}.wav")
                try:
                    audio.discard()
                finally:
                    audio.close()
            except FileNotFoundError:
                pass
            except (OSError, ProductError):
                continue
            connection.execute("DELETE FROM recording_publish_intents WHERE recording_id=?", (identifier,))
    for identifier in pending:
        with transaction(access.settings, write=True) as connection:
            record = load_recording(connection, identifier)
            if record.view.status != "deleted":
                continue
            try:
                unlink_record(access, record)
            except (OSError, ProductError):
                continue
            connection.execute("DELETE FROM recording_file_cleanup WHERE recording_id=?", (identifier,))


def maintain(access: ProductAccess, stop: Event) -> None:
    while not stop.is_set():
        try:
            clean(access)
            with transaction(access.settings) as connection:
                jobs = connection.execute(
                    "SELECT job_id FROM recording_processing_jobs WHERE status='queued' OR "
                    "(status='running' AND lease_until<=?) ORDER BY created_at LIMIT 16",
                    (access.clock().timestamp(),),
                ).fetchall()
                deletions = connection.execute(
                    "SELECT job_id FROM recording_deletion_jobs WHERE status='queued' ORDER BY created_at LIMIT 16"
                ).fetchall()
            for job in deletions:
                if stop.is_set():
                    return
                dispose(access, str(job[0]))
            for job in jobs:
                if stop.is_set():
                    return
                process(access, str(job[0]))
        except (OSError, sqlite3.Error, ProductError):
            logging.getLogger(__name__).warning("录音维护暂未完成，将按队列重试")
        stop.wait(30)
