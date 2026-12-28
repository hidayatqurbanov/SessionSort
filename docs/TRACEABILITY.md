# Связь требований, реализации и испытаний

Редакция для 1.1.6. «Проверяется автоматически» означает наличие исполняемого теста; фактический результат конкретного прогона находится в `results.json` и `tests.txt` архива релиза. Матрица не присваивает неподтверждённым ручным требованиям статус «выполнено».

| Потребность / система | SRS | Реализация | Доказательства / статус |
| --- | --- | --- | --- |
| ST-01–ST-03 / SYS-01 | FR-01–FR-07, UI-01–UI-04 | `ui.py`, `mainwindow.ui` | `test_start_readiness_and_source_removal`, `test_collection_controls_are_grouped_left_and_undo_is_separate` |
| ST-04–ST-05 / SYS-18 | FR-08–FR-11, OS-01–OS-05 | `platform.py`, `shortcut.py`, `ui.py` | Регистрация/конфликт/запись сочетания проверяются автоматически; трей и работа при другом активном приложении требуют ручного сценария |
| ST-06–ST-07 / SYS-02–SYS-04 | FR-13–FR-17 | `Session.start`, `Session.tick` | `test_existing_files_are_not_processed`, `test_off_session_does_not_process`, `test_subfolders_not_traversed`, `test_waits_for_stability` |
| ST-08–ST-10 / SYS-07–SYS-10 | FR-18–FR-21, FR-31–FR-32 | `Session.copy_file` | `test_copy_preserves_original_and_bytes`, `test_move_and_undo_without_collecting_restored_file_again`, `test_collision_during_move_preserves_both_files` |
| ST-11–ST-13 / SYS-12 | FR-22–FR-30 | `engine.py`, `Preferences` | `test_classification`, `test_custom_rules_and_masks`, `test_system_files_are_ignored` |
| ST-14 / SYS-07 | FR-31–FR-32 | Эксклюзивное создание `xb` и числовой суффикс | `test_collision_during_move_preserves_both_files`; нет перезаписи существующих байтов |
| ST-15 / SYS-13 | FR-33, FR-43–FR-47 | `HistoryStore`, `ui.py`, `report.py` | `test_history_survives_reopen_with_paths_and_mode`, `test_settings_restore_disabled_sources_and_custom_options`, `test_export_preserves_existing_file` |
| ST-16 / SYS-14–SYS-15 | FR-34–FR-39, FR-54–FR-55 | `Session.undo_last` | Изменение назначения, конфликт источника, ошибки восстановления и отключение назначения проверяются в `test_features.py`, `test_failures.py` |
| ST-17–ST-18 / SYS-16 | FR-40–FR-41 | `Preferences`, `render_operation` | Сохранение выбора — автоматические тесты; доставка системного уведомления — ручная проверка |
| ST-23 / SYS-17 | FR-50, QR-10 | `Session._tick` | `test_temporarily_unavailable_source_recovers_and_other_source_continues` |
| ST-29 / SYS-10–SYS-11 | FR-48, FR-51, QR-07–QR-08 | Проверка идентификаторов папок и файлов | Набор отказных испытаний в `test_failures.py`; физический USB — не подтверждён |
| SYS-13 / аварийный запуск | FR-52, QR-09 | Намерение до удаления; `HistoryStore` | `test_process_crash_leaves_recoverable_intent_before_and_after_delete` использует отдельный процесс |
| SYS-22 | FR-17 | Флаг остановки и фоновый поток | `test_stop_request_prevents_following_file_from_starting`, `test_stop_request_discards_pending_before_copy` |
| ST-24 / SYS-23–SYS-25 | QR-18–QR-19, ENV-01–ENV-02 | Сборки и CI | Автотесты и упаковка на двух ОС; ручной Windows GUI и весь диапазон ОС не подтверждены |
| ST-25–ST-26 / SYS-19–SYS-21 | IF-03, QR-14–QR-17, CR-01–CR-02 | Локальные файлы и системные API | Инспекция кода и моделирование отказа доступа; отдельный протокол мониторинга сети не выполнен |
| ST-28 | QR-01–QR-06 | Проектные числовые критерии | Измерения исходников выполняются `tools/performance.py`; протокол и границы подтверждения — TEST_RESULTS.md |
| QA-01–QA-02 | Порог покрытия и успешные тесты | `tools/test.py`, `.coveragerc`, workflows | `results.json`, JSON/XML/HTML-покрытие в релизе; число тестов не равно доле выполненных требований |
| CR-03 | Лицензии зависимостей | requirements-файлы и сборка | Отдельный лицензионный аудит не выполнен |

Имена методов приведены как проверяемые указатели в каталоге `tests/`. Требования, не закрытые автоматикой, проверять по [TESTING.md](TESTING.md); их нельзя считать выполненными по одному наличию соответствующей кнопки.

## Итоговые пользовательские задачи

Шаги и критерии AT-01–AT-30, IT-01–IT-02, FT-01–FT-02 и MT-01–MT-06 приведены в [ACCEPTANCE.md](ACCEPTANCE.md). Сценарии MT имеют отдельные статусы и не закрываются автоматическим покрытием.

| Дополнительный сценарий | SRS | Реализация | Проверки |
|---|---|---|---|
| Переименование до передачи | FR-56 | `Session._tick`, `_renamed_before_transfer` | `tests/test_rename.py` и IT-03; обычное удаление и отказ доступа сохраняют статус ошибки |
