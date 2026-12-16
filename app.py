import os
import time
import redis
from flask import Flask, jsonify
import sqlite3
from database import get_connection, init_db

app = Flask(__name__)
CHECKOUT_MODE = os.getenv("CHECKOUT_MODE", "safe").lower()
RACE_DELAY_SECONDS = float(
    os.getenv("RACE_DELAY_SECONDS", "0.2")
)

if CHECKOUT_MODE not in ("safe", "vulnerable", "redis"):
    raise ValueError("Invalid CHECKOUT_MODE")

redis_client = redis.Redis(
    host=os.getenv("REDIS_HOST", "redis"),
    port=6379,
    decode_responses=True,
    socket_connect_timeout=2,
    socket_timeout=5,
)
init_db()


@app.get("/")
def index():
    return jsonify({
        "project": "Race Condition Checkout Lab",
        "status": "running",
    })


@app.get("/health")
def health():
    try:
        redis_client.ping()
        redis_status = "connected"
    except redis.RedisError:
        redis_status = "unavailable"
    status_code = 200 if redis_status == "connected" else 503
    return jsonify({
        "api": "running",
        "redis": redis_status,
    }), status_code


@app.get("/users/<int:user_id>")
def get_user(user_id):
    connection = get_connection()
    try:
        user = connection.execute(
            "SELECT id, balance FROM users WHERE id = ?",
            (user_id,),
        ).fetchone()
    finally:
        connection.close()
    if user is None:
        return jsonify({"error": "User not found"}), 404
    return jsonify(dict(user))


@app.get("/users/<int:user_id>/orders")
def get_orders(user_id):
    connection = get_connection()

    try:
        orders = connection.execute(
            """
            SELECT id, user_id, price, created_at
            FROM orders
            WHERE user_id = ?
            ORDER BY id
            """,
            (user_id,),
        ).fetchall()
    finally:
        connection.close()

    return jsonify({
        "user_id": user_id,
        "orders": [dict(order) for order in orders],
    })


@app.post("/reset")
def reset():
    connection = get_connection()

    try:
        connection.execute("DELETE FROM orders")
        connection.execute(
            "UPDATE users SET balance = ? WHERE id = ?",
            (1000, 1),
        )
        connection.commit()
    finally:
        connection.close()

    return jsonify({
        "message": "Test data reset",
        "user_id": 1,
        "balance": 1000,
    })

def vulnerable_checkout(user_id, price):
    read_connection = get_connection()
    try:
        user = read_connection.execute(
            "SELECT balance FROM users WHERE id = ?",
            (user_id,)
        ).fetchone()
    finally:
        read_connection.close()

    if user is None:
        return jsonify({"error": "User not found"}), 404

    observed_balance = user["balance"]
    time.sleep(RACE_DELAY_SECONDS)

    if observed_balance < price:
        return jsonify({"error": "Insufficient balance"}), 409

    connection = get_connection()

    try:
        connection.execute(
            """
            UPDATE users
            SET balance = balance - ?
            WHERE id = ?
            """,
            (price, user_id)
        )

        order = connection.execute(
            """
            INSERT INTO orders (user_id, price)
            VALUES (?, ?)
            """,
            (user_id, price)
        )

        connection.commit()

        return jsonify({
            "message": "Purchase successful",
            "price": price,
            "order_id": order.lastrowid,
            "observed_balance": observed_balance,
            "mode": "vulnerable"
        }), 201

    except Exception:
        connection.rollback()
        raise

    finally:
        connection.close()


def checkout_transaction(user_id, price, mode):
    connection = get_connection()
    try:
        connection.execute("BEGIN IMMEDIATE")
        result = connection.execute(
            """
            UPDATE users
            SET balance = balance - ?
            WHERE id = ?
              AND balance >= ?
            """,
            (price, user_id, price)
        )

        if result.rowcount != 1:
            connection.rollback()

            return jsonify({
                "error": "Insufficient balance or user not found"
            }), 409

        order = connection.execute(
            """
            INSERT INTO orders (user_id, price)
            VALUES (?, ?)
            """,
            (user_id, price)
        )

        order_id = order.lastrowid

        connection.commit()

        return jsonify({
            "message": "Purchase successful",
            "user_id": user_id,
            "price": price,
            "order_id": order_id,
            "mode": mode
        }), 201

    except sqlite3.OperationalError as error:
        if connection.in_transaction:
            connection.rollback()

        if "locked" in str(error).lower():
            return jsonify({
                "error": "Database is busy"
            }), 503

        raise

    except Exception:
        if connection.in_transaction:
            connection.rollback()
        raise

    finally:
        connection.close()

def safe_checkout(user_id, price):
    return checkout_transaction(user_id, price, "safe")


def redis_safe_checkout(user_id, price):

    lock = redis_client.lock(
        name=f"checkout:lock:user:{user_id}",
        timeout=30,
        blocking_timeout=10
    )

    acquired = False

    try:
        acquired = lock.acquire(blocking=True)

        if not acquired:
            return jsonify({
                "error": "Redis lock timeout"
            }), 503

        return checkout_transaction(
            user_id,
            price,
            "redis_safe"
        )

    except redis.exceptions.RedisError:
        app.logger.exception("Redis operation failed")

        return jsonify({
            "error": "Redis service unavailable"
        }), 503

    finally:
        if acquired:
            try:
                lock.release()

            except redis.exceptions.LockError:
                app.logger.warning(
                    "Lock expired or no longer owned"
                )

            except redis.exceptions.RedisError:
                app.logger.exception(
                    "Redis lock release failed"
                )


@app.post("/checkout")
def checkout():
    user_id = 1
    price = 700

    if CHECKOUT_MODE == "vulnerable":
        return vulnerable_checkout(user_id, price)

    if CHECKOUT_MODE == "redis":
        return redis_safe_checkout(user_id, price)

    return safe_checkout(user_id, price)

if __name__ == "__main__":
    app.run(host="0.0.0.0", port=5000, threaded=True)
