"""
短信 API 适配器
支持阿里云短信和腾讯云短信
"""

import base64
import hashlib
import hmac
import json
import uuid
from datetime import datetime
from typing import Any

import aiohttp

from . import APIError, BaseAPIAdapter


class AliyunSMSAdapter(BaseAPIAdapter):
    """阿里云短信适配器"""

    def __init__(self, config: dict[str, Any]):
        super().__init__(config)
        self.access_key_id = config.get("access_key_id")
        self.access_key_secret = config.get("access_key_secret")
        self.sign_name = config.get("sign_name")
        self.endpoint = "http://dysmsapi.aliyuncs.com"

    def _sign(self, params: dict) -> str:
        sorted_params = sorted(params.items())
        canonicalized = "&".join(f"{k}={v}" for k, v in sorted_params)
        string_to_sign = f"GET&%2F&{canonicalized}"
        signature = hmac.new(
            f"{self.access_key_secret}&".encode(), string_to_sign.encode(), hashlib.sha1
        ).digest()
        return base64.b64encode(signature).decode()

    async def authenticate(self) -> bool:
        return bool(self.access_key_id and self.access_key_secret)

    async def send_sms(self, phone_numbers: str, template_code: str, template_param: dict) -> dict:
        # 显式注解: config.get() 载体值类型 Any | None, 异构字面量推断为
        # str | Any | None 与 aiohttp params 值类型冲突; dict[str, Any] 与实际一致
        params: dict[str, Any] = {
            "Action": "SendSms",
            "Format": "JSON",
            "Version": "2017-05-25",
            "AccessKeyId": self.access_key_id,
            "PhoneNumbers": phone_numbers,
            "SignName": self.sign_name,
            "TemplateCode": template_code,
            "TemplateParam": base64.b64encode(json.dumps(template_param).encode()).decode(),
            "Timestamp": datetime.utcnow().strftime("%Y-%m-%dT%H:%M:%SZ"),
            "SignatureMethod": "HMAC-SHA1",
            "SignatureVersion": "1.0",
            "SignatureNonce": str(uuid.uuid4()),
        }
        params["Signature"] = self._sign(params)
        async with aiohttp.ClientSession() as session:
            async with session.get(self.endpoint, params=params) as response:
                result = await response.json()
                if result.get("Code") != "OK":
                    raise APIError(f"发送失败：{result.get('Message')}")
                return result

    async def call(self, endpoint: str, method: str = "GET", **kwargs) -> dict[str, Any]:
        # BaseAPIAdapter.call 为抽象契约 (其余 14 个适配器均实现); 本适配器
        # 此前缺失 → 工厂实例化必 TypeError (潜在缺陷, 集成测试因无配置被跳过
        # 而未暴露)。send_sms 内置固定 endpoint, 通用 call 的 endpoint/method
        # 参数不适用且无合理 kwargs 映射 — 显式报错, 不发明未验证契约
        raise NotImplementedError("AliyunSMSAdapter 不支持通用 call, 请使用 send_sms()")


class TencentSMSAdapter(BaseAPIAdapter):
    """腾讯云短信适配器"""

    def __init__(self, config: dict[str, Any]):
        super().__init__(config)
        self.secret_id = config.get("secret_id")
        self.secret_key: Any = config.get("secret_key")
        self.app_id = config.get("app_id")
        self.sign_name = config.get("sign_name")
        self.endpoint = "https://sms.tencentcloudapi.com"

    async def authenticate(self) -> bool:
        return bool(self.secret_id and self.secret_key)

    async def send_sms(
        self, phone_numbers: list[str], template_id: str, template_param: list[str]
    ) -> dict:
        import base64
        import hashlib
        import hmac
        import json
        import time

        timestamp = int(time.time())
        payload = {
            "PhoneNumberSet": phone_numbers,
            "TemplateID": template_id,
            "TemplateParamSet": template_param,
            "SignName": self.sign_name,
            "SmsSdkAppId": self.app_id,
        }
        body = json.dumps(payload)
        hashed_request_payload = hashlib.sha256(body.encode()).hexdigest()
        string_to_sign = f"POST\nsms.tencentcloudapi.com\n/\n\n\n\n\n{hashed_request_payload}"
        signature_bytes = hmac.new(
            self.secret_key.encode(), string_to_sign.encode(), hashlib.sha256
        ).digest()
        signature = base64.b64encode(signature_bytes).decode()
        headers = {
            "Authorization": f"TC3-HMAC-SHA256 Credential={self.secret_id}/2023-01-01/sms/tc3_request, SignedHeaders=content-type;host, Signature={signature}",
            "Content-Type": "application/json",
            "Host": "sms.tencentcloudapi.com",
            "X-TC-Action": "SendSms",
            "X-TC-Timestamp": str(timestamp),
            "X-TC-Version": "2021-01-11",
        }
        async with aiohttp.ClientSession() as session:
            async with session.post(self.endpoint, headers=headers, data=body) as response:
                result = await response.json()
                if response.status >= 400:
                    raise APIError(f"发送失败：{result}")
                return result

    async def call(self, endpoint: str, method: str = "GET", **kwargs) -> dict[str, Any]:
        # 同 AliyunSMSAdapter: 补全抽象契约, 见该方法注释
        raise NotImplementedError("TencentSMSAdapter 不支持通用 call, 请使用 send_sms()")


def create_sms_adapter(provider: str, config: dict[str, Any]) -> BaseAPIAdapter:
    # 显式分支替代 dict+join: mypy 将异构类对象 dict 值加宽为 type[BaseAPIAdapter]
    # (抽象基类), 实例化处报 "cannot instantiate abstract class"; 分支让 mypy 直接
    # 校验各具体类, 运行时分派语义相同
    if provider == "aliyun":
        return AliyunSMSAdapter(config)
    if provider == "tencent":
        return TencentSMSAdapter(config)
    raise ValueError(f"不支持的短信提供商：{provider}")
