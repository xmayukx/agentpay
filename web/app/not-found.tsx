import Link from "next/link";

export default function NotFound() {
  return (
    <div className="wrap page">
      <h2>No such page</h2>
      <p className="mut">That product or page is not here.</p>
      <Link className="btn line" href="/">
        Back to the catalogue
      </Link>
    </div>
  );
}
