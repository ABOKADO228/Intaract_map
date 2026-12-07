import {useState} from "react";
import "./Sidebar.scss"


export default function Sidebar() {
    const [open, setOpen] = useState(false);
    return (
        <nav className={`sidebar ${open ? 'sidebar--open' : 'sidebar--closed'}`}>
            <button onClick={() => setOpen(!open)}> {open ? 'Закрыть' : 'Открыть'} </button>

            <div className="sidebar__item">
                <span className="sidebar__icon">🏠</span>
                <span className="sidebar__label">Главная</span>
            </div>

            <div className="sidebar__item">
                <span className="sidebar__icon">🗺️</span>
                <span className="sidebar__label">Карта</span>
            </div>

            <div className="sidebar__item">
                <span className="sidebar__icon">🗺️</span>
                <span className="sidebar__label">Точки</span>
            </div>
        </nav>
    )
}
