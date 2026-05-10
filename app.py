from flask import Flask, render_template, request, jsonify, session
from flask_cors import CORS
from models import db, User, BloodRecord
from config import Config
import random
import string
import time
import hmac
import hashlib
import base64
from urllib.parse import quote
import requests

app = Flask(__name__)
app.config.from_object(Config)
CORS(app, supports_credentials=True)
db.init_app(app)

# OneNET设备配置
PRODUCT_ID = "0k2X7o2PRh"
DEVICE_NAME = "three"
ACCESS_KEY = "uVdxdcWf9cNVadunJyU7R4c9ucezL7EJ0aPty9t1+b0="
API_URL = "https://iot-api.heclouds.com"


def create_token():
    """生成OneNET API访问令牌"""
    access_key = base64.b64decode(ACCESS_KEY)
    version = "2022-05-01"
    method = "sha1"
    res = f"products/{PRODUCT_ID}"
    et = int(time.time()) + 86400 * 365

    string_to_sign = f"{et}\n{method}\n{res}\n{version}"
    sign = hmac.new(access_key, string_to_sign.encode(), hashlib.sha1).digest()
    sign_b64 = base64.b64encode(sign).decode()

    token = f"version={version}&res={quote(res)}&et={et}&method={method}&sign={quote(sign_b64)}"
    print(f"[DEBUG] Token生成: version={version}, res={res}, et={et}")
    print(f"[DEBUG] StringToSign: {string_to_sign}")
    print(f"[DEBUG] Token: {token}")
    return token


# 指令下发序号，每次下发+1
_cmd_id = 0

def next_cmd_id():
    global _cmd_id
    _cmd_id = (_cmd_id % 999999999) + 1
    return str(_cmd_id)


def send_command(cmd, value):
    """向设备下发指令（物模型属性设置 thingmodel/set-device-property）"""
    token = create_token()
    url = f"{API_URL}/thingmodel/set-device-property"

    payload = {
        "product_id": PRODUCT_ID,
        "device_name": DEVICE_NAME,
        "params": {cmd: value},
    }

    print(f"[DEBUG] 指令下发 URL: {url}")
    print(f"[DEBUG] 指令下发 Payload: {payload}")

    try:
        response = requests.post(
            url,
            headers={"authorization": token, "Content-Type": "application/json"},
            json=payload,
            timeout=10,
        )
        result = response.json()
        print(f"[DEBUG] 指令响应: {result}")
        return result
    except Exception as e:
        print(f"[ERROR] 指令下发失败: {e}")
        return {"code": -1, "msg": str(e)}


def check_device_online():
    """检查设备是否在线 - 通过查询设备状态历史判断"""
    token = create_token()
    url = f"{API_URL}/device/status-history"

    # 查询最近24小时的状态变更记录
    now = int(time.time() * 1000)
    start_time = now - 24 * 60 * 60 * 1000  # 24小时前
    end_time = now

    print(f"[设备状态查询] start_time={start_time}, end_time={end_time}")
    try:
        req_params = {
            "product_id": PRODUCT_ID,
            "device_name": DEVICE_NAME,
            "start_time": start_time,
            "end_time": end_time,
            "limit": 1
        }
        print(f"[设备状态查询] 完整URL: {url}?product_id={PRODUCT_ID}&device_name={DEVICE_NAME}&start_time={start_time}&end_time={end_time}")
        response = requests.get(
            url,
            params={
                "product_id": PRODUCT_ID,
                "device_name": DEVICE_NAME,
                "start_time": start_time,
                "end_time": end_time,
                "limit": 1
            },
            headers={"authorization": token},
            timeout=10,
        )
        print(f"[设备状态查询] 响应状态码: {response.status_code}")
        print(f"[设备状态查询] 响应内容: {response.text[:200]}")
        if response.status_code == 200:
            data = response.json()
            print(f"[设备状态查询] code={data.get('code')}, list={data.get('data', {}).get('list')}")
            if data.get("code") == 0 and data.get("data", {}).get("list"):
                status_list = data["data"]["list"]
                latest_status = status_list[0].get("status")
                print(f"[设备状态查询] 最新状态: status={latest_status}")
                return latest_status == 1
            else:
                print(f"[设备状态查询] 无状态列表或code非0")
    except Exception as e:
        print(f"[设备状态查询] 异常: {e}")
    return False


def query_device_property():
    """查询设备属性，带超时判断：超过60秒未更新则视为无新数据"""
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

                if "rbc" in result and result["rbc"] is not None:
                    result["time"] = max_time
                    # 检查数据是否新鲜：超过60秒未更新视为无新数据
                    current_time = int(time.time() * 1000)
                    if max_time > 0 and (current_time - max_time) > 60000:
                        print(f"[DEBUG] 数据太旧，上传时间: {max_time}, 当前时间: {current_time}, 差值: {current_time - max_time}ms")
                        return None
                    return result
    except Exception as e:
        print(f"查询设备属性失败: {e}")

    return None


def generate_identity_code():
    """生成8位随机身份码"""
    chars = string.ascii_uppercase + string.digits
    return ''.join(random.choice(chars) for _ in range(8))


def get_blood_reference(gender):
    """获取参考范围"""
    if gender == 'male':
        rbc_range = (4.0, 5.5)
    else:
        rbc_range = (3.5, 5.0)

    return {
        'rbc': rbc_range,
        'wbc': (4.0, 10.0),
        'plt': (100, 300),
        'glu': (80, 120),
        'bl': (100, 250)
    }


def check_abnormal(value, ref_min, ref_max):
    """检查是否异常"""
    try:
        value = float(value)
    except (TypeError, ValueError):
        return False
    return value < ref_min or value > ref_max


def build_ai_prompt(record, gender):
    """构建AI分析提示词"""
    reference = get_blood_reference(gender)

    prompt = f"""【分析任务】
您是一位专业的医学检验分析师，请根据以下血液检测数据给出专业分析报告。

【检测数据】
- 红细胞(RBC): {record['rbc']} ×10¹²/L
- 白细胞(WBC): {record['wbc']} ×10⁹/L
- 血小板(PLT): {record['plt']} ×10⁹/L
- 血糖(GLU): {record['glu']} mmol/L
- 血脂(TC): {record['bl']} mmol/L

【参考范围】
- RBC: 男性(4.0-5.5)×10¹²/L, 女性(3.5-5.0)×10¹²/L
- WBC: (4.0-10.0)×10⁹/L
- PLT: (100-300)×10⁹/L
- GLU: 80-120 mmol/L
- TC(总胆固醇): 100-250 mmol/L

【分析要求】
1. 逐项分析各指标是否在正常范围内
2. 指出异常指标的临床意义
3. 给出总体健康评估
4. 提供建议(饮食、生活方式等)
5. 声明此分析仅供参考,需以医院检测为准

请用中文分点详细回答。"""

    return prompt


def call_ai_api_stream(prompt, callback):
    """流式调用AI API进行分析"""
    try:
        api_request = {
            "model": Config.AI_MODEL,
            "messages": [{"role": "user", "content": prompt}],
            "stream": True
        }

        response = requests.post(
            Config.AI_API_URL,
            headers={
                "Authorization": f"Bearer {Config.AI_API_KEY}",
                "Content-Type": "application/json"
            },
            json=api_request,
            timeout=120,
            stream=True
        )

        for line in response.iter_lines():
            if line:
                line_text = line.decode('utf-8', errors='replace')
                if line_text.startswith('data: '):
                    data = line_text[6:]
                    if data == '[DONE]':
                        break
                    try:
                        import json
                        chunk = json.loads(data)
                        if 'choices' in chunk and len(chunk['choices']) > 0:
                            delta = chunk['choices'][0].get('delta', {})
                            content = delta.get('content', '')
                            if content:
                                callback(content)
                    except:
                        pass
    except Exception as e:
        callback(f"AI API调用失败: {str(e)}")


def call_ai_api(prompt):
    """调用AI API进行分析（非流式）"""
    try:
        api_request = {
            "model": Config.AI_MODEL,
            "messages": [{"role": "user", "content": prompt}]
        }

        response = requests.post(
            Config.AI_API_URL,
            headers={
                "Authorization": f"Bearer {Config.AI_API_KEY}",
                "Content-Type": "application/json"
            },
            json=api_request,
            timeout=60
        )
        result = response.json()
        if 'choices' in result and len(result['choices']) > 0:
            return result['choices'][0]['message']['content']
        return "AI响应解析失败"
    except Exception as e:
        return f"AI API调用失败: {str(e)}"


# ============== 页面路由 ==============

@app.route('/')
def index():
    if 'user_id' not in session:
        return render_template('login.html')
    return render_template('upload.html')


@app.route('/login')
def login_page():
    if 'user_id' in session:
        return render_template('upload.html')
    return render_template('login.html')


@app.route('/register')
def register_page():
    if 'user_id' in session:
        return render_template('upload.html')
    return render_template('register.html')


@app.route('/upload')
def upload_page():
    if 'user_id' not in session:
        return render_template('login.html')
    return render_template('upload.html')


@app.route('/search')
def search_page():
    if 'user_id' not in session:
        return render_template('login.html')
    return render_template('search.html')


# ============== API路由 ==============

@app.route('/api/register', methods=['POST'])
def register():
    data = request.get_json()

    name = data.get('name')
    gender = data.get('gender')
    age = data.get('age')
    password = data.get('password')

    if not all([name, gender, age, password]):
        return jsonify({'success': False, 'message': '请填写所有字段'})

    if gender not in ['male', 'female']:
        return jsonify({'success': False, 'message': '性别输入无效'})

    if User.query.filter_by(name=name).first():
        return jsonify({'success': False, 'message': '该用户名已注册'})

    user = User(name=name, gender=gender, age=age)
    user.set_password(password)

    db.session.add(user)
    db.session.commit()

    return jsonify({'success': True, 'message': '注册成功'})


@app.route('/api/login', methods=['POST'])
def login():
    data = request.get_json()

    name = data.get('name')
    password = data.get('password')

    if not all([name, password]):
        return jsonify({'success': False, 'message': '请填写所有字段'})

    user = User.query.filter_by(name=name).first()

    if not user or not user.check_password(password):
        return jsonify({'success': False, 'message': '用户名或密码错误'})

    session['user_id'] = user.id
    session['user_name'] = user.name
    session['user_gender'] = user.gender
    session['user_age'] = user.age

    return jsonify({
        'success': True,
        'message': '登录成功',
        'user': {
            'name': user.name,
            'gender': user.gender,
            'age': user.age
        }
    })


@app.route('/api/logout', methods=['GET'])
def logout():
    session.clear()
    return jsonify({'success': True, 'message': '已退出登录'})


@app.route('/api/connection-status', methods=['GET'])
def connection_status():
    online = check_device_online()
    return jsonify({
        'connected': online,
        'locked': True,
        'identity_code': None
    })


@app.route('/api/unlock', methods=['POST'])
def unlock():
    """解锁设备，发送触发上传命令，立即返回"""
    online = check_device_online()
    if not online:
        return jsonify({'success': False, 'message': '设备不在线', 'online': False})

    identity_code = generate_identity_code()
    session['pending_identity_code'] = identity_code

    import threading
    def async_send():
        with app.app_context():
            send_command("shangc", True)

    threading.Thread(target=async_send, daemon=True).start()

    return jsonify({
        'success': True,
        'message': '已下发上传指令，请等待数据',
        'identity_code': identity_code,
        'online': True
    })


@app.route('/api/upload', methods=['POST'])
def upload():
    """从设备读取数据并保存"""
    print(f"[DEBUG] /api/upload called, session pending_code: {session.get('pending_identity_code')}")

    pending_code = session.get('pending_identity_code')
    if not pending_code:
        print("[DEBUG] No pending_code in session")
        return jsonify({'success': False, 'message': '请先解锁设备'})

    print("[DEBUG] Querying device property...")
    result = query_device_property()
    print(f"[DEBUG] query_device_property result: {result}")

    if not result or "rbc" not in result or result["rbc"] is None:
        print("[DEBUG] No rbc data in result or data is stale (>60s old)")
        return jsonify({'success': False, 'message': '未检测到新数据，请确认设备已上传或稍后重试'})

    data = {
        'rbc': result.get('rbc', 0),
        'wbc': result.get('wbc', 0),
        'plt': result.get('plt', 0),
        'glu': result.get('glu', 0),
        'bl': result.get('bl', 0),
        'lei': result.get('lei', False)
    }
    print(f"[DEBUG] Upload data: {data}")

    user_id = session.get('user_id')
    user_name = session.get('user_name')
    user_gender = session.get('user_gender', 'male')
    user_age = session.get('user_age', 30)
    print(f"[DEBUG] User info: id={user_id}, name={user_name}, gender={user_gender}, age={user_age}")

    reference = get_blood_reference(user_gender)
    is_abnormal = (
        check_abnormal(data['rbc'], *reference['rbc']) or
        check_abnormal(data['wbc'], *reference['wbc']) or
        check_abnormal(data['plt'], *reference['plt']) or
        check_abnormal(data['glu'], *reference['glu']) or
        check_abnormal(data['bl'], *reference['bl'])
    )

    print(f"[DEBUG] Saving record with identity_code: {pending_code}")
    try:
        record = BloodRecord(
            identity_code=pending_code,
            user_id=user_id,
            user_name=user_name,
            user_gender=user_gender,
            user_age=user_age,
            rbc=data['rbc'],
            wbc=data['wbc'],
            plt=data['plt'],
            glu=data['glu'],
            bl=data['bl'],
            is_abnormal=is_abnormal
        )

        db.session.add(record)
        db.session.flush()
        print(f"[DEBUG] After flush, record in session: {record.id}")
        db.session.commit()
        print(f"[DEBUG] Record saved, id: {record.id}")

        count = db.session.query(BloodRecord).count()
        print(f"[DEBUG] Total records in DB: {count}")
    except Exception as e:
        print(f"[ERROR] Database save failed: {e}")
        import traceback
        traceback.print_exc()
        db.session.rollback()
        return jsonify({'success': False, 'message': f'数据库保存失败: {str(e)}'})

    session.pop('pending_identity_code', None)

    return jsonify({
        'success': True,
        'message': '上传成功',
        'identity_code': pending_code,
        'data': record.to_dict()
    })


@app.route('/api/poll', methods=['POST'])
def poll_data():
    """轮询设备数据，超过60秒无更新视为无新数据"""
    result = query_device_property()

    if result and result.get("rbc") and result.get("time"):
        return jsonify({
            'success': True,
            'data': {
                'rbc': result.get('rbc', 0),
                'wbc': result.get('wbc', 0),
                'plt': result.get('plt', 0),
                'glu': result.get('glu', 0),
                'bl': result.get('bl', 0),
                'lei': result.get('lei', False),
                'time': result.get('time', 0),
            },
        })

    return jsonify({'success': False, 'message': '无新数据或设备未响应'})


@app.route('/api/record/<identity_code>', methods=['GET'])
def get_record(identity_code):
    print(f"[DEBUG] /api/record/{identity_code} called")
    record = BloodRecord.query.filter_by(identity_code=identity_code).first()
    print(f"[DEBUG] record found: {record is not None}")

    if not record:
        return jsonify({'success': False, 'message': '未找到该身份码的记录'})

    reference = get_blood_reference(record.user_gender or 'male')

    return jsonify({
        'success': True,
        'record': record.to_dict(),
        'reference': reference
    })


@app.route('/record-detail/<int:record_id>')
def record_detail_page(record_id):
    """记录详情页面 - 已弃用，使用前端弹窗"""
    record = BloodRecord.query.get(record_id)

    if not record:
        return "记录不存在", 404

    return render_template('record_detail.html', record=record)


# 临时保留旧页面用于兼容
@app.route('/record-detail-page/<int:record_id>')
def record_detail_page_old(record_id):
    """记录详情页面"""
    record = BloodRecord.query.get(record_id)

    if not record:
        return "记录不存在", 404

    return render_template('record_detail.html', record=record)


@app.route('/api/ai-analyze', methods=['POST'])
def ai_analyze():
    data = request.get_json()
    identity_code = data.get('identity_code')

    record = BloodRecord.query.filter_by(identity_code=identity_code).first()

    if not record:
        return jsonify({'success': False, 'message': '未找到该身份码的记录'})

    gender = record.user_gender or 'male'

    prompt = build_ai_prompt(record.to_dict(), gender)
    analysis = call_ai_api(prompt)

    return jsonify({
        'success': True,
        'analysis': analysis
    })


@app.route('/api/ai-analyze-stream', methods=['POST'])
def ai_analyze_stream():
    """流式AI分析"""
    from flask import Response
    import json

    data = request.get_json()
    identity_code = data.get('identity_code')

    record = BloodRecord.query.filter_by(identity_code=identity_code).first()

    if not record:
        return jsonify({'success': False, 'message': '未找到该身份码的记录'})

    gender = record.user_gender or 'male'
    prompt = build_ai_prompt(record.to_dict(), gender)

    def generate():
        try:
            api_request = {
                "model": Config.AI_MODEL,
                "messages": [{"role": "user", "content": prompt}],
                "stream": True
            }

            response = requests.post(
                Config.AI_API_URL,
                headers={
                    "Authorization": f"Bearer {Config.AI_API_KEY}",
                    "Content-Type": "application/json"
                },
                json=api_request,
                timeout=120,
                stream=True
            )

            # 读取原始内容并按行处理
            content = b''
            for chunk in response.iter_content(chunk_size=1024):
                content += chunk
                lines = content.decode('utf-8', errors='replace').split('\n')
                content = lines[-1].encode('utf-8') if len(lines) > 1 else b''

                for line in lines[:-1]:
                    line = line.strip()
                    if not line:
                        continue
                    if line.startswith('data: '):
                        data_str = line[6:]
                        if data_str == '[DONE]':
                            yield f"data: {json.dumps({'done': True})}\n\n"
                            return
                        try:
                            chunk_data = json.loads(data_str)
                            if 'choices' in chunk_data and len(chunk_data['choices']) > 0:
                                delta = chunk_data['choices'][0].get('delta', {})
                                content_text = delta.get('content', '')
                                if content_text:
                                    yield f"data: {json.dumps({'content': content_text})}\n\n"
                        except:
                            pass

            # 确保发送完成信号
            yield f"data: {json.dumps({'done': True})}\n\n"

        except Exception as e:
            yield f"data: {json.dumps({'error': str(e)})}\n\n"

    return Response(
        generate(),
        mimetype='text/event-stream',
        headers={
            'Cache-Control': 'no-cache',
            'X-Accel-Buffering': 'no'
        }
    )


@app.route('/api/medical-assistant', methods=['POST'])
def medical_assistant():
    """医疗智能助手问答"""
    data = request.get_json()
    question = data.get('question', '')
    history = data.get('history', [])

    if not question:
        return jsonify({'success': False, 'message': '请输入问题'})

    system_prompt = """你是一位专业、友善的全科医疗健康顾问。你的职责是：

1. 全科医疗咨询：解答各种常见疾病的症状、原因、预防等问题
2. 用药指导：提供药品使用方法、注意事项、相互作用等咨询
3. 检查指标解读：帮助理解各种体检报告、化验单、检查结果
4. 健康生活方式：提供饮食营养、运动健身、作息调整等建议
5. 心理健康支持：倾听压力、焦虑等问题，提供疏导建议
6. 急救知识科普：分享日常突发情况的应急处理方法
7. 预防保健指导：提供季节性疾病预防、疫苗接种等建议

涵盖但不限于以下常见场景：
- 内科：感冒发烧、咳嗽哮喘、胃肠不适、头痛失眠、血压血糖等
- 外科：外伤处理、疼痛缓解、术后护理等
- 儿科：儿童常见疾病、生长发育、疫苗接种等
- 妇科：月经不调、孕期保健、妇科炎症等
- 皮肤科：皮疹湿疹、痤疮过敏等
- 五官科：眼耳口鼻喉常见问题
- 骨科：关节疼痛、骨质疏松、颈椎腰椎等

重要提示：
- 你的建议仅供参考，不能替代专业医生的诊断和治疗
- 如果用户询问具体疾病诊断或治疗方案，请建议他们及时就医
- 遇到紧急情况请提醒用户立即拨打急救电话
- 回答要专业、清晰、易懂，用中文回复
- 如果问题不明确，可以请求用户补充更多信息"""

    messages = [{"role": "system", "content": system_prompt}]

    for msg in history[-10:]:
        messages.append({
            "role": msg.get("role", "user"),
            "content": msg.get("content", "")
        })

    messages.append({"role": "user", "content": question})

    try:
        # 构建API请求
        api_request = {
            "model": Config.AI_MODEL,
            "messages": messages
        }

        response = requests.post(
            Config.AI_API_URL,
            headers={
                "Authorization": f"Bearer {Config.AI_API_KEY}",
                "Content-Type": "application/json"
            },
            json=api_request,
            timeout=60
        )
        result = response.json()
        if 'choices' in result and len(result['choices']) > 0:
            answer = result['choices'][0]['message']['content']
            return jsonify({
                'success': True,
                'answer': answer
            })
        return jsonify({'success': False, 'message': 'AI响应解析失败'})
    except Exception as e:
        return jsonify({'success': False, 'message': f'AI服务调用失败: {str(e)}'})


@app.route('/api/medical-assistant-stream', methods=['POST'])
def medical_assistant_stream():
    """流式医疗智能助手问答"""
    from flask import Response
    import json

    data = request.get_json()
    question = data.get('question', '')
    history = data.get('history', [])

    if not question:
        return jsonify({'success': False, 'message': '请输入问题'})

    system_prompt = """你是一位专业、友善的全科医疗健康顾问。你的职责是：

1. 全科医疗咨询：解答各种常见疾病的症状、原因、预防等问题
2. 用药指导：提供药品使用方法、注意事项、相互作用等咨询
3. 检查指标解读：帮助理解各种体检报告、化验单、检查结果
4. 健康生活方式：提供饮食营养、运动健身、作息调整等建议
5. 心理健康支持：倾听压力、焦虑等问题，提供疏导建议
6. 急救知识科普：分享日常突发情况的应急处理方法
7. 预防保健指导：提供季节性疾病预防、疫苗接种等建议

涵盖但不限于以下常见场景：
- 内科：感冒发烧、咳嗽哮喘、胃肠不适、头痛失眠、血压血糖等
- 外科：外伤处理、疼痛缓解、术后护理等
- 儿科：儿童常见疾病、生长发育、疫苗接种等
- 妇科：月经不调、孕期保健、妇科炎症等
- 皮肤科：皮疹湿疹、痤疮过敏等
- 五官科：眼耳口鼻喉常见问题
- 骨科：关节疼痛、骨质疏松、颈椎腰椎等

重要提示：
- 你的建议仅供参考，不能替代专业医生的诊断和治疗
- 如果用户询问具体疾病诊断或治疗方案，请建议他们及时就医
- 遇到紧急情况请提醒用户立即拨打急救电话
- 回答要专业、清晰、易懂，用中文回复
- 如果问题不明确，可以请求用户补充更多信息"""

    messages = [{"role": "system", "content": system_prompt}]

    for msg in history[-10:]:
        messages.append({
            "role": msg.get("role", "user"),
            "content": msg.get("content", "")
        })

    messages.append({"role": "user", "content": question})

    def generate():
        try:
            api_request = {
                "model": Config.AI_MODEL,
                "messages": messages,
                "stream": True
            }

            response = requests.post(
                Config.AI_API_URL,
                headers={
                    "Authorization": f"Bearer {Config.AI_API_KEY}",
                    "Content-Type": "application/json"
                },
                json=api_request,
                timeout=120,
                stream=True
            )

            # 读取原始内容并按行处理
            content = b''
            for chunk in response.iter_content(chunk_size=1024):
                content += chunk
                lines = content.decode('utf-8', errors='replace').split('\n')
                content = lines[-1].encode('utf-8') if len(lines) > 1 else b''

                for line in lines[:-1]:
                    line = line.strip()
                    if not line:
                        continue
                    if line.startswith('data: '):
                        data_str = line[6:]
                        if data_str == '[DONE]':
                            yield f"data: {json.dumps({'done': True})}\n\n"
                            return
                        try:
                            chunk_data = json.loads(data_str)
                            if 'choices' in chunk_data and len(chunk_data['choices']) > 0:
                                delta = chunk_data['choices'][0].get('delta', {})
                                content_text = delta.get('content', '')
                                if content_text:
                                    yield f"data: {json.dumps({'content': content_text})}\n\n"
                        except:
                            pass

            # 确保发送完成信号
            yield f"data: {json.dumps({'done': True})}\n\n"

        except Exception as e:
            yield f"data: {json.dumps({'error': str(e)})}\n\n"

    return Response(
        generate(),
        mimetype='text/event-stream',
        headers={
            'Cache-Control': 'no-cache',
            'X-Accel-Buffering': 'no'
        }
    )


@app.route('/api/current-user', methods=['GET'])
def current_user():
    if 'user_id' not in session:
        return jsonify({'logged_in': False})

    return jsonify({
        'logged_in': True,
        'user': {
            'name': session.get('user_name'),
            'gender': session.get('user_gender'),
            'age': session.get('user_age')
        }
    })


@app.route('/api/records', methods=['GET'])
def get_records():
    """获取当前用户的历史记录"""
    print(f"[DEBUG] /api/records called, session user_id: {session.get('user_id')}")
    if 'user_id' not in session:
        print("[DEBUG] No user_id in session, returning empty")
        return jsonify([])

    records = BloodRecord.query.filter_by(user_id=session['user_id']).order_by(
        BloodRecord.created_at.desc()
    ).limit(50).all()
    print(f"[DEBUG] Found {len(records)} records for user_id {session.get('user_id')}")

    return jsonify([r.to_dict() for r in records])




@app.route('/api/records/<int:record_id>', methods=['GET'])
def get_record_by_id(record_id):
    """根据记录ID获取详情"""
    record = BloodRecord.query.get(record_id)

    if not record:
        return jsonify({'success': False, 'message': '未找到该记录'})

    gender = record.user_gender or 'male'
    reference = get_blood_reference(gender)

    return jsonify({
        'success': True,
        'record': record.to_dict(),
        'reference': reference
    })


if __name__ == '__main__':
    with app.app_context():
        db.create_all()
    app.run(host='0.0.0.0', port=5000, debug=True)
