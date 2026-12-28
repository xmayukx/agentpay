import type { Metadata } from "next";
import { Archivo } from "next/font/google";
import Link from "next/link";
import Account from "@/components/Account";
import Assistant from "@/components/Assistant";
import Gate from "@/components/Gate";
import "./globals.css";

const archivo = Archivo({ subsets: ["latin"], axes: ["wdth"] });

export const metadata: Metadata = {
  title: "Caliburn: a fictional demo store (nothing is for sale)",
  description:
    "A fictional store built to demo AgentPay, a side project. Nothing is real or for sale and no money is taken.",
  robots: { index: false, follow: false },
};

export default function Layout({ children }: { children: React.ReactNode }) {
  return (
    <html lang="en" className={archivo.className}>
      <body>
        <header>
          <div className="demo">
            Fictional demo. Nothing here is real or for sale, and no money is taken.{" "}
            <Link href="/about">Read more</Link>
          </div>
          <div className="wrap bar">
            <Link className="logo" href="/">
              <svg viewBox="0 0 18 30" aria-hidden="true">
                <path d="M0 0h7v21l2 4V30L0 17zM11 0h7v17l-7 10z" />
              </svg>
              CALIBURN
            </Link>
            <nav>
              <Link href="/#catalogue">Catalogue</Link>
              <Link href="/limit">Spending limit</Link>
              <Link href="/approvals">Approvals</Link>
              <Link href="/orders">Orders</Link>
              <Link href="/about">About this demo</Link>
            </nav>
            <Account />
          </div>
        </header>
        <main>{children}</main>
        <footer>
          <div className="wrap">
            <p>
              <b>This is not a real store.</b> Caliburn, its products, prices and orders are invented
              to demo AgentPay, a personal side project. Nothing can be bought, ordered or delivered.
            </p>
            <p>
              Made in India. Not an arms dealer or defence supplier, and not connected with the
              Government of India, the Ministry of Defence, the Indian Armed Forces, DRDO or any
              company.
            </p>
            <p>
              Photos are public-domain stand-ins. The appearance of U.S. Department of Defense (DoD)
              visual information does not imply or constitute DoD endorsement. NASA does not endorse
              this site either.
            </p>
          </div>
        </footer>
        <Assistant />
        <Gate />
      </body>
    </html>
  );
}
