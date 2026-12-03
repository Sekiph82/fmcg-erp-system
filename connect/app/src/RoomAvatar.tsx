import { useEffect, useState } from "react";
import { Avatar } from "@vector-im/compound-web";
import { mediaUrl, sdk } from "./matrix";
import { dmPartner, isDM, roomTitle } from "./rooms";

export default function RoomAvatar({ room, size = "44px" }: { room: sdk.Room; size?: string }) {
  const partner = isDM(room) ? dmPartner(room) : undefined;
  const mxc = partner?.getMxcAvatarUrl() ?? room.getMxcAvatarUrl() ?? undefined;
  const [src, setSrc] = useState<string>();
  useEffect(() => { let live = true; mediaUrl(mxc, { w: 96, h: 96 })?.then((u) => live && setSrc(u)).catch(() => {}); return () => { live = false; }; }, [mxc]);
  return <Avatar id={partner?.userId ?? room.roomId} name={roomTitle(room)} src={src} size={size} />;
}
