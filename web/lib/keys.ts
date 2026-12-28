/**
 * The signing key. It is made in this browser and marked unexportable: the page can ask it
 * to sign, but nothing can read the private half out, and it is never sent anywhere.
 */
import { call } from "./client";
import { base64, enrolmentMessage } from "./terms";

type Kept = { userId: string; keyId: string; privateKey: CryptoKey };
type Listed = { id: string; revoked: boolean };

function store<T>(mode: IDBTransactionMode, use: (s: IDBObjectStore) => IDBRequest<T>): Promise<T> {
  return new Promise((done, fail) => {
    const open = indexedDB.open("caliburn", 1);
    open.onupgradeneeded = () => open.result.createObjectStore("keys", { keyPath: "userId" });
    open.onerror = () => fail(open.error);
    open.onsuccess = () => {
      const transaction = open.result.transaction("keys", mode);
      const request = use(transaction.objectStore("keys"));
      transaction.oncomplete = () => done(request.result);
      transaction.onerror = transaction.onabort = () => fail(transaction.error);
    };
  });
}

export const sign = async (key: CryptoKey, message: string) =>
  base64(await crypto.subtle.sign("Ed25519", key, new TextEncoder().encode(message)));

/** This browser's key for the user, enrolling a new one (with the password) if it has none. */
export async function signingKey(userId: string, password: string): Promise<Kept> {
  const kept = await store<Kept | undefined>("readonly", (s) => s.get(userId));
  if (kept) {
    const listed = await call<Listed[]>("/api/guard/keys");
    if (listed.some((k) => k.id === kept.keyId && !k.revoked)) return kept;
  }
  if (!password) throw new Error("Type your password to register a signing key for this browser.");
  const pair = (await crypto.subtle.generateKey("Ed25519", false, ["sign", "verify"])) as CryptoKeyPair;
  const publicKey = base64(await crypto.subtle.exportKey("raw", pair.publicKey));
  const signature = await sign(pair.privateKey, enrolmentMessage(userId, publicKey));
  const { id } = await call<Listed>("/api/guard/keys", "POST", {
    password,
    public_key: publicKey,
    signature,
  });
  const made = { userId, keyId: id, privateKey: pair.privateKey };
  await store("readwrite", (s) => s.put(made));
  return made;
}
