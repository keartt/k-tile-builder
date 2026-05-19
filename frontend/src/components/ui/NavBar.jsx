import { NavLink } from 'react-router-dom';

/**
 * NavBar — global-nav (44px black) + sub-nav (52px frosted parchment).
 *
 * sub-nav 의 좌측은 카테고리명, 우측은 페이지별 CTA 슬롯.
 *
 * @param {{
 *   subTitle?: string,
 *   subActions?: React.ReactNode,
 *   subMeta?: React.ReactNode,
 * }} props
 */
export function NavBar({ subTitle, subActions, subMeta }) {
  return (
    <>
      <nav className="global-nav" aria-label="primary">
        <div className="global-nav__inner">
          <span className="global-nav__brand">k_tile_builder</span>
          <div className="global-nav__links">
            <NavLink
              to="/"
              end
              className={({ isActive }) =>
                `global-nav__link${isActive ? ' is-active' : ''}`
              }
            >
              타일셋
            </NavLink>
            <NavLink
              to="/upload"
              className={({ isActive }) =>
                `global-nav__link${isActive ? ' is-active' : ''}`
              }
            >
              업로드
            </NavLink>
            <NavLink
              to="/multi-viewer"
              className={({ isActive }) =>
                `global-nav__link${isActive ? ' is-active' : ''}`
              }
            >
              멀티 뷰어
            </NavLink>
          </div>
          <div className="global-nav__spacer" />
        </div>
      </nav>

      {(subTitle || subActions || subMeta) && (
        <div className="sub-nav" role="navigation" aria-label="page">
          <div className="sub-nav__inner">
            {subTitle && <div className="sub-nav__title">{subTitle}</div>}
            {subMeta && <div className="sub-nav__meta">{subMeta}</div>}
            {subActions && <div className="sub-nav__cta">{subActions}</div>}
          </div>
        </div>
      )}
    </>
  );
}
