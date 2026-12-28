"use client";

import Image from "next/image";
import Link from "next/link";
import { useState } from "react";
import AskToBuy from "./AskToBuy";

export type Card = { id: string; name: string; description: string; price: string; category: string };

export default function Catalogue({ cards }: { cards: Card[] }) {
  const [chosen, setChosen] = useState("All");
  const categories = ["All", ...new Set(cards.map((card) => card.category))];
  const shown = cards.filter((card) => chosen === "All" || card.category === chosen);

  return (
    <div className="wrap" id="catalogue">
      <div className="head">
        <div>
          <h2>Catalogue</h2>
          <span className="mut">
            {shown.length} fictional {shown.length === 1 ? "product" : "products"}
          </span>
        </div>
        <div className="tabs">
          {categories.map((category) => (
            <button key={category} aria-pressed={category === chosen} onClick={() => setChosen(category)}>
              {category}
            </button>
          ))}
        </div>
      </div>
      <div className="grid">
        {shown.map((card) => (
          <article key={card.id} className="card">
            <Link href={`/p/${card.id}`}>
              <span className="pic">
                <Image src={`/img/${card.id}.jpg`} alt="" fill sizes="(max-width: 760px) 50vw, 25vw" />
              </span>
              <span className="spread">
                <h3>{card.name}</h3>
                <span className="price">{card.price}</span>
              </span>
              <span className="mut">{card.description}</span>
            </Link>
            <AskToBuy name={card.name} small />
          </article>
        ))}
      </div>
    </div>
  );
}
