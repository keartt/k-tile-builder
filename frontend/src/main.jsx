import React from 'react';
import ReactDOM from 'react-dom/client';
import { App } from './App';

// 디자인 토큰 → reset → base → 공통 UI css 순서. 다른 모든 컴포넌트는 이 위에 의존.
import './styles/tokens.css';
import './styles/reset.css';
import './styles/base.css';
import './components/ui/ui.css';

ReactDOM.createRoot(document.getElementById('root')).render(
  <React.StrictMode>
    <App />
  </React.StrictMode>,
);
