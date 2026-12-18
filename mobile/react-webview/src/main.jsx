import { createRoot } from 'react-dom/client'
import { Component } from 'react'
import './index.css'
import MapView from './MapView/MapView.jsx'

if (import.meta.env.PROD && location.protocol !== 'file:' && 'serviceWorker' in navigator) {
    navigator.serviceWorker.register('./sw.js').catch(() => {
        // Android bundles the shell. Web offline reload requires HTTPS/service-worker support.
        console.warn('Не удалось подготовить запуск сайта без интернета.');
    });
}

class LocalDataBoundary extends Component {
    state = { failed: false };
    static getDerivedStateFromError() { return { failed: true }; }
    render() {
        return this.state.failed ? <main style={{ padding: 32, fontFamily: 'sans-serif' }}><h1>Не удалось открыть приложение</h1><p>Локальные данные не удалены. Обратитесь к администратору, чтобы восстановить доступ к ним.</p></main> : this.props.children;
    }
}
createRoot(document.getElementById('root')).render(
    <LocalDataBoundary>
        <div id="container__MapView">
            <MapView />
        </div>
    </LocalDataBoundary>,
)
