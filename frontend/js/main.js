// Логика для index.html.
// IIFE: изолируем переменные, наружу ничего не выставляем.

(function() {
    'use strict';

    // Получаем элементы DOM
    const greetingEl = document.getElementById('greeting');
    const errorEl = document.getElementById('error');
    const infoBtn = document.getElementById('info-btn');

    // Показать ошибку
    function showError(message) {
        errorEl.textContent = message;
        errorEl.classList.remove('hidden');
        greetingEl.textContent = 'Ошибка';
    }

    // Точка входа: инициализация и запрос приветствия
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

        // 3. Запрос приветствия у сервера
        try {
            const result = await window.TelegramApp.apiPost('/api/hello');
            greetingEl.textContent = result.message;
            infoBtn.classList.remove('hidden');
        } catch (e) {
            showError(e.message);
        }
    }

    // Обработчик кнопки "Информация"
    infoBtn.addEventListener('click', function() {
        window.location.href = 'info.html';
    });

    // Запуск
    start();
})();