import Link from "next/link";

export default function About() {
  return (
    <div className="wrap page">
      <h2>About this demo</h2>
      <p>
        Caliburn is a made-up store. It exists to show AgentPay, a personal side project: an AI
        assistant may shop, but separate code checks a spending limit before anything is paid.
      </p>
      <h3>What is fake</h3>
      <ul>
        <li>The company, logo, products, descriptions and prices.</li>
        <li>Every order and payment. Payments run in Stripe’s test mode, which moves no money.</li>
      </ul>
      <h3>If you are in India</h3>
      <ul>
        <li>
          This project does not sell, offer, broker, import, export or make arms, ammunition or
          defence equipment, under the Arms Act, 1959 or any other law.
        </li>
        <li>
          It is not connected with the Government of India, the Ministry of Defence, the Indian
          Armed Forces or DRDO.
        </li>
        <li>It collects no money, in rupees or any other currency.</li>
      </ul>
      <h3>Photos</h3>
      <p>
        Public-domain photos of real hardware stand in for the invented products. The appearance of
        U.S. Department of Defense (DoD) visual information does not imply or constitute DoD
        endorsement.
      </p>
      <Link className="btn" href="/">
        Back to the demo
      </Link>
    </div>
  );
}
