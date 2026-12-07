import { createRoot } from 'react-dom/client'
import './index.css'
import MapView from './MapView/MapView.jsx'
import Sidebar from "./ActionMenu/Sidebar.jsx";

createRoot(document.getElementById('root')).render(
    <>
        <div id="container__Sidebar">
            <Sidebar />
        </div>
        <div id="container__MapView">
            <MapView />
        </div>
    </>,
)
