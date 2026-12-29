// Общая логика для работы с Telegram WebApp.
// IIFE: изолируем область видимости, наружу выставляем только window.TelegramApp.

(function() {
    'use strict';

    window.TelegramApp = {
        // Геттер: всегда возвращает актуальный Telegram.WebApp
        get tg() {
            return window.Telegram?.WebApp;
        },

        // Инициализация: ready + expand
        init() {
            const tg = this.tg;
            if (!tg) {
                console.warn('Telegram WebApp SDK не загружен');
                return false;
            }
            tg.ready();
            tg.expand();
            return true;
        },

        // Получить подписанную строку initData (или null, если пусто)
        getInitData() {
            const tg = this.tg;
            if (!tg) return null;
            const initData = tg.initData;
            return initData && initData.length > 0 ? initData : null;
        },

        // Получить данные пользователя БЕЗ проверки (только для отображения)
        getUserUnsafe() {
            const tg = this.tg;
            if (!tg) return null;
            return tg.initDataUnsafe?.user || null;
        },

        // POST-запрос с автоматическим добавлением initData в тело
        async apiPost(path, body = {}) {
            const initData = this.getInitData();
            if (!initData) {
                throw new Error('initData пуст. Откройте приложение через Telegram.');
            }

            const response = await fetch(path, {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ ...body, initData }),
            });

            if (!response.ok) {
                const errorData = await response.json().catch(() => ({}));
                throw new Error(errorData.detail || `HTTP ${response.status}`);
            }

            return response.json();
        },

        // GET-запрос с initData в query-параметрах
        async apiGet(path, params = {}) {
            const initData = this.getInitData();
            if (!initData) {
                throw new Error('initData пуст. Откройте приложение через Telegram.');
            }

            const query = new URLSearchParams({ ...params, init_data: initData }).toString();
            const response = await fetch(`${path}?${query}`);

            if (!response.ok) {
                const errorData = await response.json().catch(() => ({}));
                throw new Error(errorData.detail || `HTTP ${response.status}`);
            }

            return response.json();
        },
    };
})();