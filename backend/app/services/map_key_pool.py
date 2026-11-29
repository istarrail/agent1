from dotenv import load_dotenv
import os

load_dotenv()

#数组维护key池
map_key = [k.strip() for k in (os.getenv("TIANDITU_KEYS") or "").split(",") if k.strip()]

#全局指针
index = 0

def get_key():
    #global声明此方法会修改全局变量index
    global index
    if not map_key:
        raise RuntimeError("TIANDITU_KEYS 未配置可用的地图瓦片 Key")
    #获取当前索引对应的key
    key = map_key[index]
    #指针+1
    index = (index + 1) % len(map_key)
    return key

