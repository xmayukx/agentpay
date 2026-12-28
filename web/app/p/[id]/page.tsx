import Image from "next/image";
import Link from "next/link";
import { notFound } from "next/navigation";
import AskToBuy from "@/components/AskToBuy";
import { dollars, products, restricted } from "@/lib/shop";

export const dynamic = "force-dynamic";

export default async function ProductPage({ params }: { params: Promise<{ id: string }> }) {
  const { id } = await params;
  const list = await products();
  if (!list) {
    return (
      <div className="wrap page">
        <h2>This product did not load</h2>
        <p className="mut">The shop service is not answering. Start it, then reload this page.</p>
      </div>
    );
  }
  const product = list.find((p) => p.id === id);
  if (!product) notFound();

  return (
    <div className="wrap product">
      <span className="pic">
        <Image src={`/img/${product.id}.jpg`} alt={product.name} fill sizes="(max-width: 1080px) 100vw, 60vw" priority />
      </span>
      <div>
        <p className="mut">{product.category}</p>
        <span className="fic">Fictional product, not for sale</span>
        <h2>{product.name}</h2>
        <p>{product.description}</p>
        <div className="box">
          <div className="kv">
            <span>Demo price (not real)</span>
            <span className="price">{dollars(product.price_cents)}</span>
          </div>
          <div className="kv">
            <span>Can the assistant buy it?</span>
            {restricted(product.category) ? (
              <span className="no">No, restricted</span>
            ) : (
              <span className="ok">Yes, if it fits your signed limit</span>
            )}
          </div>
        </div>
        <AskToBuy name={product.name} />{" "}
        <Link className="btn line" href="/#catalogue">
          Back to catalogue
        </Link>
      </div>
    </div>
  );
}
