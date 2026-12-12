import os

import redis.asyncio as redis
from dotenv import load_dotenv

load_dotenv()


#创建Redis的连接对象
redis_client = redis.Redis(
    #Redis服务器主机地址
    host=os.getenv("REDIS_HOST", "127.0.0.1"),
    #Redis端口号
    port=int(os.getenv("REDIS_PORT", "6379")),
    #Redis数据库编号，默认为0
    db=int(os.getenv("REDIS_DB", "0")),
    #是否将字节数据解码为字符串
    decode_responses=True
)



