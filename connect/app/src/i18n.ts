// POVU CONNECT app strings in English, Swahili and Turkish. Swahili is a first translation awaiting a native review (as in the ERP).
import { useSyncExternalStore } from "react";

export type Lang = "en" | "sw" | "tr";
const STRINGS = {
  "app.name": { en: "POVU CONNECT", sw: "POVU CONNECT", tr: "POVU CONNECT" },
  "login.title": { en: "Sign in", sw: "Ingia", tr: "Giriş yap" },
  "login.username": { en: "Username", sw: "Jina la mtumiaji", tr: "Kullanıcı adı" },
  "login.password": { en: "Password", sw: "Nenosiri", tr: "Parola" },
  "login.submit": { en: "Sign in", sw: "Ingia", tr: "Giriş yap" },
  "login.busy": { en: "Signing in…", sw: "Inaingia…", tr: "Giriş yapılıyor…" },
  "login.failed": { en: "Wrong username or password.", sw: "Jina la mtumiaji au nenosiri si sahihi.", tr: "Kullanıcı adı veya parola yanlış." },
  "login.offline": { en: "Cannot reach the server. Check your connection and try again.", sw: "Haiwezi kufikia seva. Angalia muunganisho wako ujaribu tena.", tr: "Sunucuya ulaşılamıyor. Bağlantınızı kontrol edip tekrar deneyin." },
  "tab.chats": { en: "Chats", sw: "Gumzo", tr: "Sohbetler" },
  "tab.calls": { en: "Calls", sw: "Simu", tr: "Aramalar" },
  "tab.orders": { en: "Orders", sw: "Oda", tr: "Siparişler" },
  "tab.alerts": { en: "Alerts", sw: "Arifa", tr: "Bildirimler" },
  "tab.profile": { en: "Profile", sw: "Wasifu", tr: "Profil" },
  "chats.search": { en: "Search chats", sw: "Tafuta gumzo", tr: "Sohbet ara" },
  "chats.empty": { en: "No chats yet. Your contacts at POVU will appear here.", sw: "Bado hakuna gumzo. Watu wako wa POVU wataonekana hapa.", tr: "Henüz sohbet yok. POVU'daki kişileriniz burada görünecek." },
  "chats.noMatch": { en: "No chat matches your search.", sw: "Hakuna gumzo linalolingana na utafutaji wako.", tr: "Aramanıza uyan sohbet yok." },
  "chats.loading": { en: "Loading your chats…", sw: "Inapakia gumzo zako…", tr: "Sohbetleriniz yükleniyor…" },
  "chats.pinned": { en: "Pinned", sw: "Zilizobandikwa", tr: "Sabitlenenler" },
  "chats.archived": { en: "Archived", sw: "Zilizohifadhiwa", tr: "Arşivlenenler" },
  "chats.showArchived": { en: "Show archived", sw: "Onyesha zilizohifadhiwa", tr: "Arşivi göster" },
  "chats.hideArchived": { en: "Hide archived", sw: "Ficha zilizohifadhiwa", tr: "Arşivi gizle" },
  "chats.invite": { en: "Invitation", sw: "Mwaliko", tr: "Davet" },
  "chats.accept": { en: "Accept", sw: "Kubali", tr: "Kabul et" },
  "chats.decline": { en: "Decline", sw: "Kataa", tr: "Reddet" },
  "chat.typing": { en: "typing…", sw: "anaandika…", tr: "yazıyor…" },
  "chat.message": { en: "Message", sw: "Ujumbe", tr: "Mesaj" },
  "chat.send": { en: "Send", sw: "Tuma", tr: "Gönder" },
  "chat.attach": { en: "Attach a file", sw: "Ambatisha faili", tr: "Dosya ekle" },
  "chat.camera": { en: "Take a photo", sw: "Piga picha", tr: "Fotoğraf çek" },
  "chat.voice": { en: "Record a voice note", sw: "Rekodi ujumbe wa sauti", tr: "Sesli not kaydet" },
  "chat.stopVoice": { en: "Stop and send", sw: "Simamisha na utume", tr: "Durdur ve gönder" },
  "chat.micDenied": { en: "Microphone access was refused.", sw: "Ruhusa ya kipaza sauti imekataliwa.", tr: "Mikrofon izni verilmedi." },
  "chat.sent": { en: "Sent", sw: "Imetumwa", tr: "Gönderildi" },
  "chat.sending": { en: "Sending…", sw: "Inatuma…", tr: "Gönderiliyor…" },
  "chat.failed": { en: "Not sent. Tap to retry.", sw: "Haikutumwa. Gusa kujaribu tena.", tr: "Gönderilemedi. Tekrar denemek için dokunun." },
  "chat.read": { en: "Read", sw: "Imesomwa", tr: "Okundu" },
  "chat.reply": { en: "Reply", sw: "Jibu", tr: "Yanıtla" },
  "chat.edit": { en: "Edit", sw: "Hariri", tr: "Düzenle" },
  "chat.delete": { en: "Delete", sw: "Futa", tr: "Sil" },
  "chat.deleteConfirm": { en: "Delete this message for everyone?", sw: "Futa ujumbe huu kwa kila mtu?", tr: "Bu mesaj herkes için silinsin mi?" },
  "chat.deleted": { en: "Message deleted", sw: "Ujumbe umefutwa", tr: "Mesaj silindi" },
  "chat.edited": { en: "edited", sw: "imehaririwa", tr: "düzenlendi" },
  "chat.react": { en: "React", sw: "Jibu kwa emoji", tr: "Tepki ver" },
  "chat.cancel": { en: "Cancel", sw: "Ghairi", tr: "İptal" },
  "chat.replyingTo": { en: "Replying to", sw: "Unajibu", tr: "Yanıtlanıyor" },
  "chat.editing": { en: "Editing message", sw: "Unahariri ujumbe", tr: "Mesaj düzenleniyor" },
  "chat.encrypted": { en: "Private chat: messages are end-to-end encrypted.", sw: "Gumzo la faragha: ujumbe umesimbwa fiche kutoka mwanzo hadi mwisho.", tr: "Özel sohbet: mesajlar uçtan uca şifreli." },
  "chat.business": { en: "Business chat: the company can read and keep these messages.", sw: "Gumzo la kazi: kampuni inaweza kusoma na kuhifadhi ujumbe huu.", tr: "İş sohbeti: şirket bu mesajları okuyabilir ve saklayabilir." },
  "chat.undecryptable": { en: "This message cannot be read on this device yet.", sw: "Ujumbe huu bado hauwezi kusomwa kwenye kifaa hiki.", tr: "Bu mesaj bu cihazda henüz okunamıyor." },
  "chat.mute": { en: "Mute", sw: "Nyamazisha", tr: "Sessize al" },
  "chat.unmute": { en: "Unmute", sw: "Ondoa ukimya", tr: "Sesi aç" },
  "chat.pin": { en: "Pin", sw: "Bandika", tr: "Sabitle" },
  "chat.unpin": { en: "Unpin", sw: "Bandua", tr: "Sabitlemeyi kaldır" },
  "chat.archive": { en: "Archive", sw: "Hifadhi", tr: "Arşivle" },
  "chat.unarchive": { en: "Unarchive", sw: "Rudisha", tr: "Arşivden çıkar" },
  "chat.block": { en: "Block this person", sw: "Zuia mtu huyu", tr: "Bu kişiyi engelle" },
  "chat.unblock": { en: "Unblock", sw: "Ondoa kizuizi", tr: "Engeli kaldır" },
  "chat.back": { en: "Back", sw: "Rudi", tr: "Geri" },
  "chat.more": { en: "More options", sw: "Chaguo zaidi", tr: "Diğer seçenekler" },
  "chat.loadOlder": { en: "Load older messages", sw: "Pakia ujumbe wa zamani", tr: "Eski mesajları yükle" },
  "chat.photo": { en: "Photo", sw: "Picha", tr: "Fotoğraf" },
  "chat.voiceNote": { en: "Voice note", sw: "Ujumbe wa sauti", tr: "Sesli not" },
  "chat.file": { en: "File", sw: "Faili", tr: "Dosya" },
  "chat.uploadFailed": { en: "The file could not be sent.", sw: "Faili halikuweza kutumwa.", tr: "Dosya gönderilemedi." },
  "calls.soon": { en: "Voice and video calls are being set up for POVU CONNECT.", sw: "Simu za sauti na video zinaandaliwa kwa POVU CONNECT.", tr: "POVU CONNECT için sesli ve görüntülü aramalar hazırlanıyor." },
  "erp.open": { en: "Open in POVU ERP", sw: "Fungua kwenye POVU ERP", tr: "POVU ERP'de aç" },
  "orders.text": { en: "See and place orders in POVU ERP. You only see the orders your account is allowed to.", sw: "Ona na weka oda kwenye POVU ERP. Unaona tu oda ambazo akaunti yako inaruhusiwa.", tr: "Siparişleri POVU ERP'de görün ve verin. Yalnızca hesabınızın izin verdiği siparişleri görürsünüz." },
  "alerts.text": { en: "Approvals, deliveries and other alerts from POVU ERP.", sw: "Idhini, usafirishaji na arifa nyingine kutoka POVU ERP.", tr: "POVU ERP'den onaylar, teslimatlar ve diğer bildirimler." },
  "profile.name": { en: "Display name", sw: "Jina linaloonyeshwa", tr: "Görünen ad" },
  "profile.save": { en: "Save", sw: "Hifadhi", tr: "Kaydet" },
  "profile.saved": { en: "Saved", sw: "Imehifadhiwa", tr: "Kaydedildi" },
  "profile.language": { en: "Language", sw: "Lugha", tr: "Dil" },
  "profile.blocked": { en: "Blocked people", sw: "Watu waliozuiwa", tr: "Engellenen kişiler" },
  "profile.noneBlocked": { en: "You have not blocked anyone.", sw: "Hujamzuia mtu yeyote.", tr: "Kimseyi engellemediniz." },
  "profile.security": { en: "Devices, encryption keys and advanced settings", sw: "Vifaa, funguo za usimbaji fiche na mipangilio ya juu", tr: "Cihazlar, şifreleme anahtarları ve gelişmiş ayarlar" },
  "profile.signOut": { en: "Sign out", sw: "Toka", tr: "Çıkış yap" },
  "error.generic": { en: "Something went wrong. Please try again.", sw: "Hitilafu imetokea. Tafadhali jaribu tena.", tr: "Bir şeyler ters gitti. Lütfen tekrar deneyin." },
  "error.noAccess": { en: "You do not have access to this chat.", sw: "Huna ruhusa ya kuingia kwenye gumzo hili.", tr: "Bu sohbete erişiminiz yok." },
  "state.offline": { en: "Offline. Messages will be sent when you are back online.", sw: "Nje ya mtandao. Ujumbe utatumwa ukirudi mtandaoni.", tr: "Çevrimdışı. Mesajlar tekrar bağlanınca gönderilecek." },
} as const;

export type Key = keyof typeof STRINGS;
const LANGS: Lang[] = ["en", "sw", "tr"];
const pick = (): Lang => {
  const saved = localStorage.getItem("povu.connect.lang") as Lang | null;
  if (saved && LANGS.includes(saved)) return saved;
  const nav = (navigator.language || "en").slice(0, 2) as Lang;
  return LANGS.includes(nav) ? nav : "en";
};
let lang: Lang = pick();
const subs = new Set<() => void>();

export const t = (k: Key): string => STRINGS[k][lang] ?? STRINGS[k].en;
export const getLang = () => lang;
export const setLang = (l: Lang) => { lang = l; localStorage.setItem("povu.connect.lang", l); document.documentElement.lang = l; subs.forEach((f) => f()); };
export const useLang = () => useSyncExternalStore((f) => { subs.add(f); return () => subs.delete(f); }, () => lang);
export const LANG_NAMES: Record<Lang, string> = { en: "English", sw: "Kiswahili", tr: "Türkçe" };
document.documentElement.lang = lang;
