TechnoInvest Trading Lab 8.0 — integrated Windows/VPS TLS Hotfix
=======================================

Для ошибки на Windows VPS:
[SSL: CERTIFICATE_VERIFY_FAILED] unable to get local issuer certificate

Что изменено:
1. На Windows приложение в первую очередь использует системное хранилище сертификатов
   Windows через CryptoAPI (truststore).
2. Для резервного режима добавлен актуальный CA bundle certifi.
3. Проверка сертификата и имени сервера НЕ отключается.
4. Добавлен CHECK_SSL_VPS.bat для диагностики VPS.
5. Можно указать утвержденный собственный CA bundle через переменную среды
   TECHNOINVEST_CA_FILE=C:\path\company-ca.pem
   Это полезно только если на VPS используется легитимная SSL inspection / private PKI.

Порядок на VPS:
A. Распакуйте проект.
B. Запустите BUILD_WINDOWS.bat (пересоберите EXE с SSL hotfix).
C. Запустите dist\TechnoInvestSmartMoney\TechnoInvestSmartMoney.exe.
D. Если ошибка осталась, запустите CHECK_SSL_VPS.bat и сохраните вывод.

Быстрая системная проверка в PowerShell/CMD:
  curl.exe -Iv https://ws.xapi.pro/demo
  powershell -Command "Get-Date"
  powershell -Command "Test-NetConnection ws.xapi.pro -Port 443"

Если curl.exe тоже сообщает ошибку сертификата, проблема находится в Windows/VPS,
а не в приложении: обновите Windows/root certificates и проверьте прокси/SSL inspection.

НЕ используйте CERT_NONE и не отключайте проверку TLS для реальной торговли.
