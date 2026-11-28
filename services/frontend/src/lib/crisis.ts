// "call or text 988" -> "tel:988". Contacts without a short number stay plain text.
export function phoneLink(contact: string): string | null {
  const number = contact.match(/\b(\d{3})\b/)?.[1];
  return number ? `tel:${number}` : null;
}
