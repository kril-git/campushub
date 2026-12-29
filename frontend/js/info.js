// Логика для info.html.
// IIFE: изолируем переменные, наружу ничего не выставляем.

(function() {
    'use strict';

    // Получаем элементы DOM
    const contentEl = document.getElementById('info-content');
    const errorEl = document.getElementById('error');
    const backBtn = document.getElementById('back-btn');

    // Показать ошибку
    function showError(message) {
        errorEl.textContent = message;
        errorEl.classList.remove('hidden');
        contentEl.textContent = 'Ошибка';
    }

    // Точка входа: инициализация и запрос данных
    async function start() {
        // 1. Инициализация Telegram WebApp
        const tgReady = window.TelegramApp.init();
        if (!tgReady) {
            showError('Откройте приложение через Telegram.');
            return;
        }

        // 2. Проверка initData
        const initData = window.TelegramApp.getInitData();
        if (!initData) {
            showError('initData пуст. Откройте приложение через Telegram.');
            return;
        }

        // 3. Запрос данных у сервера
        try {
            const result = await window.TelegramApp.apiPost('/api/hello');
            contentEl.innerHTML = `
                <p><strong>Ответ сервера:</strong> ${result.message}</p>
                <p>Это тестовая страница информации. Здесь будет отображаться полезная информация о квизах, правилах и т.д.</p>
            `;
        } catch (e) {
            showError(e.message);
        }
    }

    // Обработчик кнопки "Назад"
    backBtn.addEventListener('click', function() {
        window.location.href = 'index.html';
    });

    // Запуск
    start();
})();