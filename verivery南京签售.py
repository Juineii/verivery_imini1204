from datetime import datetime
import requests
import time
import logging
import pandas as pd
import os
import subprocess
import threading  # 新增：用于推送线程

# 配置日志
logging.basicConfig(
    level=logging.ERROR,
    format="%(asctime)s - %(levelname)s - %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
    encoding='utf-8'
)

# ==================== 需要您修改的配置 ====================
CSV_FILENAME = "VERIVERY南京签售.csv"          # 爬虫生成的 CSV 文件名
GITHUB_REPO = "Juineii/taeyong_imini0527"       # 您的仓库名
GITHUB_BRANCH = "main"                         # 默认分支（可能是 main 或 master）
PUSH_INTERVAL = 60                             # 推送检查间隔（秒）
# 请通过环境变量 GITHUB_TOKEN 设置 Personal Access Token，或者直接替换下面的占位符（不安全，仅测试用）
# ========================================================

# ================== 全局线程安全变量 ==================
lines_since_last_push = 0          # 自上次推送后新增的CSV行数
lines_lock = threading.Lock()      # 保护计数器的锁
file_lock = threading.Lock()       # 保护CSV文件读写的锁


def git_push_update():
    """
    将最新的 CSV 文件提交并推送到 GitHub
    返回: True 表示推送成功, False 表示失败
    """
    try:
        token = os.environ.get('GITHUB_TOKEN')
        if not token:
            # 如果环境变量未设置，尝试使用硬编码（请务必替换成真实 Token！）
            # 注意：硬编码 Token 有安全风险，建议使用环境变量
            token = "fansign"  # 请替换为您的 Personal Access Token
            logging.warning("使用代码中硬编码的 Token，建议通过环境变量 GITHUB_TOKEN 设置")

        remote_url = f"https://{token}@github.com/{GITHUB_REPO}.git"

        # 添加 CSV 文件到暂存区
        subprocess.run(['git', 'add', CSV_FILENAME], check=True, capture_output=True, timeout=30)

        # 检查是否有文件变化（避免空提交）
        result = subprocess.run(['git', 'diff', '--cached', '--quiet'], capture_output=True, timeout=30)
        if result.returncode != 0:
            timestamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            commit_msg = f"自动更新数据 {timestamp}"
            subprocess.run(['git', 'commit', '-m', commit_msg], check=True, capture_output=True, timeout=30)
            subprocess.run(
                ['git', 'push', remote_url, f'HEAD:{GITHUB_BRANCH}'],
                check=True,
                capture_output=True,
                text=True,
                timeout=30
            )
            print(f"✅ 已推送到 GitHub: {commit_msg}")
            return True
        else:
            print("⏭️  CSV 文件无变化，跳过推送")
            return True

    except subprocess.TimeoutExpired:
        print("❌ Git 操作超时 (30秒)，推送失败")
        return False
    except subprocess.CalledProcessError as e:
        logging.error(f"Git 操作失败: {e.stderr if e.stderr else e}")
        return False
    except Exception as e:
        logging.error(f"推送过程中发生错误: {e}")
        return False


def write_to_csv(product_name, data):
    """将库存变化写入CSV文件，并累加计数器（不触发推送）"""
    global lines_since_last_push
    try:
        with file_lock:   # 防止与推送线程同时操作文件
            if os.path.exists(CSV_FILENAME):
                df_existing = pd.read_csv(CSV_FILENAME, encoding='utf-8-sig')
            else:
                df_existing = pd.DataFrame(columns=['时间', '商品名称', '库存变化', '单笔销量'])

            new_row = pd.DataFrame([data])
            df_updated = pd.concat([df_existing, new_row], ignore_index=True)
            df_updated.to_csv(CSV_FILENAME, index=False, encoding='utf-8-sig')

        print(f"💾 数据已写入 {CSV_FILENAME}")

        # 增加计数器（线程安全）
        with lines_lock:
            lines_since_last_push += 1

    except Exception as e:
        print(f"❌ 写入CSV失败: {e}")
        logging.error(f"写入CSV失败: {e}")


# 定义需要监控的商品列表
PRODUCTS = [
    {"id": "59453125", "name": "大陆地址"},
    {"id": "59453129", "name": "非大陆地址"},
    # 可以继续添加更多商品
]


def get_stock(product_id):
    url = "https://www.imini.tv/mallorder/api/detail.php"
    headers = {
        "Content-Type": "application/x-www-form-urlencoded; charset=UTF-8",
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
        "X-Requested-With": "XMLHttpRequest",
    }
    data = {"pro_id": product_id}

    try:
        response = requests.post(url, headers=headers, data=data)
        response.raise_for_status()
        response_data = response.json()

        if "data" in response_data and "pro_stock" in response_data["data"]:
            return int(response_data["data"]["pro_stock"])
        else:
            logging.warning("Unexpected response format for product %s: %s", product_id, response_data)
            return None

    except requests.RequestException as e:
        logging.error("Request failed for product %s: %s", product_id, e)
        return None


# ================== 推送工作线程 ==================
def push_worker():
    global lines_since_last_push
    while True:
        time.sleep(PUSH_INTERVAL)
        with lines_lock:
            pending = lines_since_last_push
        if pending > 0:
            print(f"⏰ 定时推送：有 {pending} 条新数据待推送")
            with file_lock:
                success = git_push_update()
            if success:
                with lines_lock:
                    lines_since_last_push = 0
                print("✅ 推送成功，计数器已归零")
            else:
                print("⚠️ 推送失败，下次再试")


def monitor_stock(interval):
    last_stock = {}  # 用于存储每个商品的最后库存

    while True:
        for product in PRODUCTS:
            product_id = product["id"]
            product_name = product["name"]

            stock = get_stock(product_id)
            if stock is not None:
                now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

                if last_stock.get(product_id) is None:
                    # 初始库存记录
                    data = {
                        '时间': now,
                        '商品名称': product_name,
                        '库存变化': f"初始库存: {stock}",
                        '单笔销量': 0
                    }
                    write_to_csv(product_name, data)
                    print(f"{now} - 商品: {product_name}, 初始库存: {stock}")
                elif stock != last_stock[product_id]:
                    diff = last_stock[product_id] - stock
                    data = {
                        '时间': now,
                        '商品名称': product_name,
                        '库存变化': f"{last_stock[product_id]} -> {stock}",
                        '单笔销量': diff
                    }
                    write_to_csv(product_name, data)
                    print(f"{now} - 商品: {product_name}, 库存变化: {last_stock[product_id]} -> {stock} 销量变化: {diff}")

                last_stock[product_id] = stock

        time.sleep(interval)


if __name__ == "__main__":
    monitor_interval = 5  # 监控间隔（秒）

    # 启动推送守护线程
    push_thread = threading.Thread(target=push_worker, daemon=True)
    push_thread.start()

    try:
        monitor_stock(monitor_interval)
    except KeyboardInterrupt:
        print("\n监控程序被用户终止")
        # 退出前推送剩余数据
        with lines_lock:
            pending = lines_since_last_push
        if pending > 0:
            print(f"正在推送剩余的 {pending} 条数据...")
            with file_lock:
                success = git_push_update()
            if success:
                with lines_lock:
                    lines_since_last_push = 0
                print("✅ 剩余数据已推送")
            else:
                print("⚠️ 剩余数据推送失败，请手动检查")
        else:
            print("无待推送数据")