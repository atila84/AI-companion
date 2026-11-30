import { Link } from "react-router-dom";

/** Nothing here. */
export function NotFoundPage(): React.JSX.Element {
  return (
    <div className="page page--narrow stack">
      <h1 className="page-title">We couldn't find that.</h1>
      <p>It may have been removed, or the address is wrong.</p>
      <Link className="button button--primary" to="/">
        See all characters
      </Link>
    </div>
  );
}
