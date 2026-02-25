import os
import subprocess
import time
import uuid
import xml.etree.ElementTree as ET
from datetime import datetime
import logging
from pathlib import Path
import sys
import shutil
import tempfile
import pycdlib

def get_wix_path(relative_path):
    """Корректный путь к ресурсам WiX"""
    try:
        base_path = sys._MEIPASS
    except AttributeError:
        base_path = os.path.abspath(".")
    return os.path.join(base_path, relative_path)

LOG_FILE = "app.log"

logging.basicConfig(
    level=logging.INFO,
    format='%(message)s',
    handlers=[
        logging.FileHandler(LOG_FILE, encoding='utf-8'),
    ]
)

# Пути к WiX инструментам
CANDLE_PATH = get_wix_path(r"tools/WiX Toolset v3.14\bin\candle.exe")
LIGHT_PATH = get_wix_path(r"tools/WiX Toolset v3.14\bin\light.exe")

# Пути к файлам
wxs_path = "installer.wxs"             # Входной WXS-файл для компиляции
wxsobj_path = "installer.wxsobj"       # Промежуточный объектный файл
msi_output_path = ""           # Итоговый MSI-пакет

def extract_iso_and_find_exe(iso_path):
    """
    Извлекает ISO во временную папку и возвращает путь к самому большому exe.
    """
    temp_dir = tempfile.mkdtemp(prefix="iso_extract_")
    logging.info(f"📂 Извлечение ISO во временную папку: {temp_dir}")

    iso = pycdlib.PyCdlib()
    exe_files = []

    try:
        iso.open(iso_path)
        logging.info(f"📀 ISO успешно открыт: {iso_path}")

        try:

            # Рекурсивный обход всех файлов и папок в ISO
            for dirname, dirlist, filelist in iso.walk(iso_path='/'):
                local_dir = os.path.join(temp_dir, dirname.lstrip('/'))
                os.makedirs(local_dir, exist_ok=True)

                for f in filelist:
                    iso_file_path = os.path.join(dirname, f).replace('\\', '/')
                    local_file_path = os.path.join(local_dir, f)

                    with open(local_file_path, 'wb') as outfp:
                        iso.get_file_from_iso_fp(outfp, iso_path=iso_file_path)

                    if f.lower().endswith('.exe'):
                        exe_files.append(local_file_path)
        except Exception as e:
            logging.error(f"❌ Ошибка при работе с  извлечением EXE из ISO: {e}")

        iso.close()
        logging.info(f"✅ ISO полностью извлечён. Найдено {len(exe_files)} .exe файлов.")

    except Exception as e:
        logging.error(f"❌ Ошибка при работе с ISO: {e}")
        if iso:
            iso.close()
        shutil.rmtree(temp_dir, ignore_errors=True)
        return None, None

    if not exe_files:
        logging.error("❌ Внутри ISO не найдено ни одного .exe файла!")
        shutil.rmtree(temp_dir, ignore_errors=True)
        return None, None

    exe_files.sort(key=lambda p: os.path.getsize(p), reverse=True)
    chosen_exe = exe_files[0]
    logging.info(f"🎯 Выбран .exe для конвертации: {chosen_exe} (размер: {os.path.getsize(chosen_exe)} байт)")

    return chosen_exe, temp_dir

def create_wxs_with_media(exe_path, wxs_path, silent_params=""):
    """Генерирует XML-файл WXS для установщика MSI на основе указанного exe-файла."""

    base_name = os.path.splitext(os.path.basename(exe_path))[0]
    product_name = f"{base_name} Installer"
    shortcut_name = f"Start {base_name}"
    target_exe = f"[INSTALLFOLDER]{os.path.basename(exe_path)}"

    logging.info(f"[{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}] 🚀 Начало генерации WXS-файла...")
    logging.info(f"   → Исходный файл: {exe_path}")
    logging.info(f"   → Выходной файл: {wxs_path}")
    logging.info(f"   → Имя продукта: {product_name}")
    logging.info(f"   → Имя ярлыка: {shortcut_name}")
    if silent_params:
        logging.info(f"   → Параметры тихой установки: {silent_params}")

    # Генерация уникальных GUID
    guid_product = str(uuid.uuid4())
    guid_component = str(uuid.uuid4())

    logging.info(f"   → Сгенерирован GUID продукта: {guid_product}")
    logging.info(f"   → Сгенерирован GUID компонента: {guid_component}")

    # Создание корневого элемента Wix
    wix = ET.Element('Wix', xmlns="http://schemas.microsoft.com/wix/2006/wi")
    product = ET.SubElement(wix, 'Product',
                            Id='*',
                            Name=product_name,
                            Language='1033',
                            Version='1.0.0.0',
                            Manufacturer='MyCompany',
                            UpgradeCode='12345678-1234-1234-1234-1234567890ab')

    # Пакет настройки
    ET.SubElement(product, 'Package', InstallerVersion='200', Compressed='yes', InstallScope='perMachine')

    # Медиа-кабинет
    ET.SubElement(product, 'Media', Id='1', Cabinet='media1.cab', EmbedCab='yes')

    # Дерево каталогов
    directory_root = ET.SubElement(product, 'Directory', Id='TARGETDIR', Name='SourceDir')
    program_files = ET.SubElement(directory_root, 'Directory', Id='ProgramFilesFolder')
    app_dir = ET.SubElement(program_files, 'Directory', Id='INSTALLFOLDER', Name=base_name)
    logging.info(f"   → Создана структура каталогов: TARGETDIR → ProgramFilesFolder → {base_name}")

    # Основной компонент
    main_component = ET.SubElement(app_dir, 'Component', Id='MainComponent', Guid=guid_component, KeyPath='yes')

    # Добавление файла
    ET.SubElement(main_component, 'File', Id='MyExeFile', Source=exe_path)

    # Создание ярлыка
    ET.SubElement(main_component, 'Shortcut',
                  Id='ShortcutToApp',
                  Name=shortcut_name,
                  Description=f'Launch {product_name}',
                  Target=target_exe,
                  WorkingDirectory='INSTALLFOLDER')
    logging.info(f"   → Добавлен ярлык '{shortcut_name}' с рабочей директорией INSTALLFOLDER")

    # CustomAction: запуск exe после установки с переданными параметрами
    custom_action = ET.SubElement(product, 'CustomAction',
                                  Id='RunExeAfterInstall',
                                  FileKey='MyExeFile',
                                  ExeCommand=silent_params,
                                  Return='asyncNoWait')
    logging.info(f"   → Создан CustomAction 'RunExeAfterInstall' с параметрами: '{silent_params}'")

    # Установка последовательности
    install_sequence = ET.SubElement(product, 'InstallExecuteSequence')
    ET.SubElement(install_sequence, 'Custom',
                  Action='RunExeAfterInstall',
                  After='InstallFinalize')
    logging.info("   → Добавлен Custom в InstallExecuteSequence: запуск после InstallFinalize")

    # Feature
    feature = ET.SubElement(product, 'Feature', Id='MainFeature', Level='1')
    ET.SubElement(feature, 'ComponentRef', Id='MainComponent')
    logging.info("   → Создана Feature 'MainFeature' с ссылкой на компонент MainComponent")

    # Запись в файл
    tree = ET.ElementTree(wix)
    tree.write(wxs_path, encoding='utf-8', xml_declaration=True)
    logging.info(f"✅ Успешно сохранён WXS-файл: {wxs_path}")
    logging.info(f"   → Размер файла: {len(open(wxs_path, 'rb').read())} байт\n")



def main_process(input_path, curr_path, silent_params=""):
    # ========================
    # ОСНОВНОЙ ПРОЦЕСС СБОРКИ
    # ========================

    wxs_path = curr_path + "/installer.wxs"
    wxsobj_path = curr_path + "/installer.wxsobj"


    ext = os.path.splitext(input_path)[1].lower()
    temp_dir_to_clean = None

    if ext == ".iso":
        logging.info("📀 Обнаружен ISO-образ. Запускаем извлечение...")
        exe_path, temp_dir = extract_iso_and_find_exe(input_path)
        if exe_path is None:
            logging.error("❌ Не удалось извлечь .exe из ISO. Завершение.")
            return
        temp_dir_to_clean = temp_dir
        input_path = exe_path
    elif ext == ".exe":
        input_path = input_path
    else:
        logging.error(f"❌ Неподдерживаемый формат файла: {ext}")
        return


    msi_output_path = curr_path + "/" + str(Path(input_path).name).split(".")[0] + ".msi"


    logging.info("🔧 ПРОЦЕСС СБОРКИ MSI-УСТАНОВЩИКА")


    if not input_path or not os.path.exists(input_path):
        logging.info(f"❌ ОШИБКА: Исходный файл '{input_path}' не найден!")
        exit(1)
    else:
        logging.info(f"✅ Исходный файл найден: {input_path} ({os.path.getsize(input_path)} байт)")
    current_time = time.time()

    logging.info("\nГЕНЕРАЦИЯ WXS-ФАЙЛА")
    create_wxs_with_media(input_path, wxs_path, silent_params)   # передаём параметры

    logging.info(f"\nКОМПИЛЯЦИЯ WXS → WXSOBJ")
    logging.info(f"   → Команда: {CANDLE_PATH} {wxs_path} -o {wxsobj_path}")

    try:
        result_candle = subprocess.run([CANDLE_PATH, wxs_path, "-o", wxsobj_path],
                                       capture_output=True, text=True, check=True)
        logging.info(f"✅ Успешно скомпилировано: {wxsobj_path}")
        os.remove(wxs_path)

        if result_candle.stdout:
            logging.info(f"   → Вывод candle: {result_candle.stdout.strip()}")
    except subprocess.CalledProcessError as e:
        logging.info(f"❌ ОШИБКА компиляции candle.exe:")
        logging.info(f"   → Код ошибки: {e.returncode}")
        logging.info(f"   → Ошибка: {e.stderr}")
        exit(1)

    logging.info(f"\nЛИНКОВКА WXSOBJ → MSI")
    logging.info(f"   → Команда: {LIGHT_PATH} {wxsobj_path} -o {msi_output_path}")

    try:
        result_light = subprocess.run([LIGHT_PATH, wxsobj_path, "-o", msi_output_path],
                                      capture_output=True, text=True, check=True)
        logging.info(f"✅ Успешно создан MSI-пакет: {msi_output_path}")
        os.remove(wxsobj_path)

        for f in os.listdir(curr_path):
            if f.endswith('.wixpdb'):
                os.remove(curr_path + "/" + str(f))
        if result_light.stdout:
            logging.info(f"   → Вывод light: {result_light.stdout.strip()}")
    except subprocess.CalledProcessError as e:
        logging.info(f"❌ ОШИБКА линковки light.exe:")
        logging.info(f"   → Код ошибки: {e.returncode}")
        logging.info(f"   → Ошибка: {e.stderr}")
        exit(1)

    if temp_dir_to_clean and os.path.exists(temp_dir_to_clean):
        shutil.rmtree(temp_dir_to_clean, ignore_errors=True)
        logging.info(f"🧹 Временная папка {temp_dir_to_clean} удалена.")

    #Финальный отчет

    logging.info("🎉 УСТАНОВЩИК УСПЕШНО СОЗДАН!")

    logging.info(f"📁 Выходной файл: {os.path.abspath(msi_output_path)}")
    logging.info(f"📦 Размер: {os.path.getsize(msi_output_path)} байт")
    logging.info(f"⏱️  Время завершения: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")
    logging.info("\n✅ Готово. Установщик можно использовать для развертывания.")

    logging.info("\n")
    logging.info("=" * 82)
    logging.info("\n")