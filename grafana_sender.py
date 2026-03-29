#!/usr/bin/python3
import os
import requests
import logging
import json
import time
import sys
from datetime import datetime

import threading
import croniter
from watchdog.observers import Observer
from watchdog.events import FileSystemEventHandler, FileSystemEvent

logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(levelname)s - %(message)s',
    handlers=[
        logging.FileHandler("report_bot.log"),
        logging.StreamHandler(sys.stdout)
    ]
)


class UniversalDeliveryProvider:
    def __init__(self, config_str: str):
        self.config = json.loads(os.path.expandvars(config_str))
        self.name = self.config.get("name", "Unknown System")

    def send(self, file_path: str, message: str) -> bool:
        url = self.config.get("url")
        if not url:
            logging.error(f"[{self.name}] URL не указан в конфигурации")
            return False

        method = self.config.get("method", "POST").upper()
        file_field = self.config.get("file_field", "document")
        caption_field = self.config.get("caption_field", "caption")
        headers = self.config.get("headers", {})
        payload = self.config.get("payload", {}).copy()

        if caption_field:
            payload[caption_field] = message

        try:
            with open(file_path, 'rb') as f:
                files = {file_field: f}
                logging.info(f"[{self.name}] Отправка отчёта на {url}...")
                response = requests.request(
                    method=method,
                    url=url,
                    headers=headers,
                    data=payload,
                    files=files,
                    timeout=120
                )
                response.raise_for_status()
            logging.info(f"[{self.name}] Успешно отправлено!")
            return True
        except Exception as e:
            logging.error(f"[{self.name}] Ошибка отправки: {e}")
            return False


class ConfigMapHandler(FileSystemEventHandler):
    def __init__(self, reload_callback):
        super().__init__()
        self.reload_callback = reload_callback
        self.last_reload_time = 0
        self.cooldown = 5.0

    def on_any_event(self, event: FileSystemEvent):
        if event.is_directory:
            return
        if any(x in event.src_path for x in ['.tmp', '..202']):
            return
        now = time.time()
        if now - self.last_reload_time < self.cooldown:
            return
        logging.info(f"Watchdog: изменение конфигурации → {os.path.basename(event.src_path)}")
        self.last_reload_time = now

        try:
            logging.info("=== Конфигурация изменилась! Перезагрузка ===")
            self.reload_callback()
        except Exception as e:
            logging.error(f"Ошибка при перезагрузке конфигурации: {e}")

class ConfigWatcher:
    def __init__(self, config_dir: str, reload_callback):
        self.config_dir = config_dir
        self.reload_callback = reload_callback
        self.observer = None
        self.running = False

    def start(self):
        if self.running:
            return
        handler = ConfigMapHandler(self.reload_callback)
        self.observer = Observer()
        self.observer.schedule(handler, self.config_dir, recursive=False)
        self.observer.start()
        self.running = True
        logging.info(f"✅ ConfigWatcher (watchdog) запущен. Мониторим: {self.config_dir}")

    def stop(self):
        if self.observer and self.running:
            self.observer.stop()
            self.observer.join(timeout=5.0)
            self.running = False
            logging.info("ConfigWatcher остановлен")


class ReportingEngine:
    def __init__(self, config_dir: str = "/etc/config"):
        self.config_dir = config_dir
        self.format = "png"
        self.width = "1280"
        self.height = "720"
        self.filename = "report.png"
        self.schedule_str = "57 * * * *"
        self.report_message = ""
        self.token = ""
        self.dashboards = []
        self.providers = []
        self.reload_config()

    def _read_file(self, filename: str) -> str:
        path = os.path.join(self.config_dir, filename)
        if os.path.exists(path):
            try:
                with open(path, 'r', encoding='utf-8') as f:
                    return f.read().strip()
            except Exception as e:
                logging.error(f"Ошибка чтения {filename}: {e}")
        return os.getenv(filename, "")

    def reload_config(self):
        logging.info("=== Перезагрузка конфигурации из /etc/config ===")

        self.token = self._read_file("GRAFANA_TOKEN")
        self.width = self._read_file("WIDTH") or "1280"
        self.height = self._read_file("HEIGHT") or "720"
        self.format = self._read_file("REPORT_FORMAT") or "png"
        self.report_message = self._read_file("REPORT_MESSAGE") or ""
        self.filename = f"report.{self.format}"
        self.schedule_str = self._read_file("SCHEDULE") or "57 * * * *"
        logging.info(f"Новое расписание: {self.schedule_str}")
        dashboards_str = self._read_file("DASHBOARD_LIST")

        try:
            self.dashboards = json.loads(dashboards_str) if dashboards_str else []
        except json.JSONDecodeError as e:
            logging.error(f"Ошибка парсинга DASHBOARD_LIST: {e}")
            self.dashboards = []

        self.providers.clear()
        try:
            for filename in sorted(os.listdir(self.config_dir)):
                if filename.endswith("_CONFIG"):
                    path = os.path.join(self.config_dir, filename)
                    with open(path, 'r', encoding='utf-8') as f:
                        config_str = f.read().strip()
                    if config_str:
                        provider = UniversalDeliveryProvider(config_str)
                        self.providers.append(provider)
                        logging.info(f"✓ Загружен провайдер: {provider.name}")
        except Exception as e:
            logging.error(f"Ошибка загрузки провайдеров: {e}")

        logging.info(f"Загружено: {len(self.dashboards)} дашбордов | {len(self.providers)} провайдеров")


    def generate_report(self, url: str, custom_width: str = None, custom_height: str = None) -> bool:
        if not self.token:
            logging.error("Токен не настроен")
            return False

        w = custom_width or self.width
        h = custom_height or self.height

        enrichment = f"width={w}&height={h}&kiosk"
        separator = "&" if "?" in url else "?"
        full_url = f"{url}{separator}{enrichment}"

        logging.info(f"Запрос Grafana: {full_url}")
        headers = {"Authorization": f"Bearer {self.token}"}

        try:
            response = requests.get(full_url, headers=headers, timeout=120)
            response.raise_for_status()
            with open(self.filename, 'wb') as f:
                f.write(response.content)
            logging.info(f"Отчёт скачан ({len(response.content)} байт)")
            return True
        except Exception as e:
            logging.error(f"Ошибка скачивания дашборда: {e}")
            return False

    def distribute(self, message: str):
        if not os.path.exists(self.filename):
            logging.error(f"Файл {self.filename} не найден")
            return

        success_count = 0
        for provider in self.providers:
            for attempt in range(1, 4):
                if provider.send(self.filename, message):
                    success_count += 1
                    break
                time.sleep(20)

        logging.info(f"Рассылка завершена. Успешно: {success_count}/{len(self.providers)}")

    def cleanup(self):
        if os.path.exists(self.filename):
            try:
                os.remove(self.filename)
                logging.debug("Временный файл удалён")
            except Exception as e:
                logging.warning(f"Не удалось удалить файл: {e}")


def run_iteration(engine: ReportingEngine):
    if not engine.dashboards:
        logging.error("Список дашбордов пуст!")
        return

    logging.info(f"=== Запуск генерации отчётов ({len(engine.dashboards)} дашбордов) ===")

    for i, db_item in enumerate(engine.dashboards):
        logging.info(f"Дашборд {i+1}/{len(engine.dashboards)}")
        if isinstance(db_item, dict):
           url = db_item.get("url")
           custom_width = db_item.get("width")
           custom_height = db_item.get("height")
        else:
           url = db_item
           custom_width = None
           custom_height = None

        if not url:
           logging.warning(f"Пропуск дашборда {i + 1}: URL не найден")
           continue

        if engine.generate_report(url, custom_width, custom_height):
            msg = f"{engine.report_message}"
            engine.distribute(msg)
        else:
            logging.warning(f"Не удалось сгенерировать отчёт для дашборда {i+1}")

        engine.cleanup()
        time.sleep(5)


def main():
    config_dir = os.getenv("CONFIG_DIR", "/etc/config")
    engine = ReportingEngine(config_dir)

    if not engine.providers:
        logging.error("Нет активных провайдеров доставки! Проверьте ConfigMap/Secret.")
        sys.exit(1)

    reload_event = threading.Event()
    def reload_and_signal():
        engine.reload_config()
        reload_event.set()

    watcher = ConfigWatcher(config_dir, reload_and_signal)
    watcher.start()

    logging.info(f"Report Bot запущен | Расписание: {engine.schedule_str} | "
                 f"Провайдеров: {len(engine.providers)} | Дашбордов: {len(engine.dashboards)}")

    logging.info("=== Первый запуск при старте контейнера ===")
    run_iteration(engine)

    try:
        while True:
            reload_event.clear()
            now = datetime.now()
            cron = croniter.croniter(engine.schedule_str, now)
            next_run = cron.get_next(datetime)
            wait_seconds = (next_run - now).total_seconds()
            logging.info(f"Следующий запуск по расписанию: {next_run.strftime('%Y-%m-%d %H:%M:%S')} "
                         f"(через {int(wait_seconds)} сек.)")

            interrupted = reload_event.wait(timeout=wait_seconds)

            if interrupted:
                logging.info(
                    "⏰ Сон прерван из-за обновления конфигурации. Пересчитываем время..."
                )
                continue

            logging.info("=== Запуск планового цикла отчетности ===")
            run_iteration(engine)

    except KeyboardInterrupt:
        logging.info("Получен сигнал завершения")
    except Exception as e:
        logging.error(f"Критическая ошибка в главном цикле: {e}")
    finally:
        watcher.stop()
        logging.info("Report Bot завершил работу")


if __name__ == "__main__":
    main()