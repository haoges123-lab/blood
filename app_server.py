from flask import Flask, render_template, jsonify, request
import random
import string
import mysql.connector
import requests
from datetime import datetime
import time
import hmac
import hashlib
import base64
from urllib.parse import quote

app = Flask(__name__)

PRODUCT_ID = "0k2X7o2PRh"
DEVICE_NAME = "three"
ACCESS_KEY = "uVdxdcWf9cNVadunJyU7R4c9ucezL7EJ0aPty9t1+b0="

API_URL = "https://iot-api.heclouds.com"

DB_CONFIG = {
    "host": "localhost",
    "port": 3306,
    "user": "root",
    "password": "123456",
    "database": "blood_app",
}


def create_token():
    access_key = base64.b64decode(ACCESS_KEY)
    version = "2022-05-01"
    method = "sha1"
    res = f"products/{PRODUCT_ID}"
    et = int(time.time()) + 86400 * 365

    string_to_sign = f"{et}\n{method}\n{res}\n{version}"
    sign = hmac.new(access_key, string_to_sign.encode(), hashlib.sha1).digest()
    sign_b64 = base64.b64encode(sign).decode()

    token = f"version={version}&res={quote(res)}&et={et}&method={method}&sign={quote(sign_b64)}"
    return token


def init_database():
    try:
        conn = mysql.connector.connect(**DB_CONFIG)
        cursor = conn.cursor()
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS blood_records (
                id INT AUTO_INCREMENT PRIMARY KEY,
                auth_code VARCHAR(10) NOT NULL,
                rbc FLOAT NOT NULL,
                wbc FLOAT NOT NULL,
                plt FLOAT NOT NULL,
                glu FLOAT NOT NULL,
                bl FLOAT NOT NULL,
                status VARCHAR(10),
                create_time DATETIME NOT NULL
            )
        """)
        conn.commit()
        cursor.close()
        conn.close()
        print("数据库初始化成功")
    except Exception as e:
        print(f"数据库初始化失败: {e}")


def send_command(cmd, value):
    token = create_token()
    url = f"{API_URL}/thingmodel/set-device-property"

    payload = {
        "product_id": PRODUCT_ID,
        "device_name": DEVICE_NAME,
        "params": {cmd: value},
    }

    try:
        response = requests.post(
            url,
            headers={"authorization": token, "Content-Type": "application/json"},
            json=payload,
            timeout=10,
        )

        result = response.json()
        print(f"指令响应: code={result.get('code')}")

        return result

    except Exception as e:
        print(f"指令下发失败: {e}")
        return {"code": -1}


def check_device_online():
    token = create_token()
    url = f"{API_URL}/device/info"

    try:
        response = requests.get(
            url,
            params={"product_id": PRODUCT_ID, "device_name": DEVICE_NAME},
            headers={"authorization": token},
            timeout=10,
        )

        print(f"[设备状态] 完整响应: {response.text}")
        if response.status_code == 200:
            data = response.json()
            if data.get("code") == 0 and data.get("data"):
                online_val = data["data"].get("online")
                print(f"[设备状态] online字段值: {online_val}, 类型: {type(online_val)}")
                return online_val in (True, 1, "true", "1")
            else:
                print(f"[设备状态] data为空或code不为0: {data}")
    except Exception as e:
        print(f"查询设备在线状态失败: {e}")

    return False


def query_device_property():
    token = create_token()
    url = f"{API_URL}/thingmodel/query-device-property"

    try:
        response = requests.get(
            url,
            params={"product_id": PRODUCT_ID, "device_name": DEVICE_NAME},
            headers={"authorization": token},
            timeout=10,
        )

        if response.status_code == 200:
            data = response.json()
            if data.get("code") == 0 and data.get("data"):
                props = data["data"]

                result = {}
                max_time = 0

                for prop_id in ["rbc", "wbc", "plt", "glu", "bl", "lei", "jies"]:
                    prop = next(
                        (p for p in props if p.get("identifier") == prop_id), None
                    )
                    if prop:
                        value = prop.get("value", 0)
                        if prop_id in ["lei", "jies"]:
                            value = (
                                str(value).lower() == "true"
                                if isinstance(value, str)
                                else bool(value)
                            )
                        result[prop_id] = value

                        prop_time = prop.get("time", 0)
                        if prop_time > max_time:
                            max_time = prop_time

                if result.get("rbc") is not None:
                    result["time"] = max_time
                    print(f"获取到数据: rbc={result.get('rbc')}, time={max_time}")

                return result
    except Exception as e:
        print(f"查询设备属性失败: {e}")

    return None


@app.route("/")
def index():
    return render_template("index.html")


@app.route("/api/status")
def status():
    online = check_device_online()
    return jsonify({"online": online})


@app.route("/api/poll", methods=["POST"])
def poll_data():
    result = query_device_property()

    if result and result.get("rbc") and result.get("time"):
        return jsonify(
            {
                "success": True,
                "data": {
                    "rbc": result.get("rbc", 0),
                    "wbc": result.get("wbc", 0),
                    "plt": result.get("plt", 0),
                    "glu": result.get("glu", 0),
                    "bl": result.get("bl", 0),
                    "lei": result.get("lei", False),
                    "time": result.get("time", 0),
                },
            }
        )

    return jsonify({"success": False})


@app.route("/api/unlock", methods=["POST"])
def unlock():
    online = check_device_online()
    if not online:
        return jsonify({"success": False, "message": "设备不在线", "online": False})

    chars = string.ascii_uppercase + string.ascii_lowercase + string.digits
    auth_code = "".join(random.choice(chars) for _ in range(6))

    result = send_command("shangc", True)

    if result.get("code") == 0:
        return jsonify(
            {
                "success": True,
                "auth_code": auth_code,
                "message": "解锁成功，已下发上传指令",
                "online": True,
            }
        )
    else:
        return jsonify({"success": False, "message": "指令下发失败", "online": True})


@app.route("/api/save", methods=["POST"])
def save():
    req_data = request.get_json()
    auth_code = req_data.get("auth_code")
    data = req_data.get("data", {})

    if not auth_code or not data.get("rbc"):
        return jsonify({"success": False, "message": "数据不完整"})

    try:
        conn = mysql.connector.connect(**DB_CONFIG)
        cursor = conn.cursor()

        status = "异常" if data.get("lei") else "正常"

        cursor.execute(
            """
            INSERT INTO blood_records 
            (auth_code, rbc, wbc, plt, glu, bl, status, create_time)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
        """,
            (
                auth_code,
                data.get("rbc", 0),
                data.get("wbc", 0),
                data.get("plt", 0),
                data.get("glu", 0),
                data.get("bl", 0),
                status,
                datetime.now(),
            ),
        )

        conn.commit()
        cursor.close()
        conn.close()

        send_command("jies", True)

        return jsonify({"success": True, "message": "数据已保存"})
    except Exception as e:
        return jsonify({"success": False, "message": str(e)})


@app.route("/api/records")
def get_records():
    try:
        conn = mysql.connector.connect(**DB_CONFIG)
        cursor = conn.cursor(dictionary=True)
        cursor.execute("""
            SELECT auth_code, rbc, wbc, plt, glu, bl, status, create_time 
            FROM blood_records 
            ORDER BY id DESC 
            LIMIT 50
        """)
        rows = cursor.fetchall()
        for row in rows:
            if hasattr(row["create_time"], "strftime"):
                row["create_time"] = row["create_time"].strftime("%Y-%m-%d %H:%M")
        cursor.close()
        conn.close()
        return jsonify(rows)
    except Exception as e:
        print(f"查询历史记录失败: {e}")
        return jsonify([])


if __name__ == "__main__":
    init_database()
    app.run(host="127.0.0.1", port=5000, debug=False, threaded=True)
