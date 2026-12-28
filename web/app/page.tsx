import Catalogue from "@/components/Catalogue";
import { dollars, products } from "@/lib/shop";

export const dynamic = "force-dynamic";

export default async function Home() {
  const list = await products();
  return (
    <>
      <section className="hero">
        <div className="wrap">
          <h1>
            Autonomy for
            <br />
            air, sea and ground.
          </h1>
          <p>
            A fictional store. Invented drones, aircraft and interceptors, bought by an assistant
            that can only spend what you have signed for.
          </p>
          <a className="btn" href="#catalogue">
            See the catalogue
          </a>
        </div>
      </section>
      {list ? (
        <Catalogue
          cards={list.map((p) => ({ ...p, price: dollars(p.price_cents) }))}
        />
      ) : (
        <div className="wrap page" id="catalogue">
          <h2>The catalogue did not load</h2>
          <p className="mut">The shop service is not answering. Start it, then reload this page.</p>
        </div>
      )}
    </>
  );
}
