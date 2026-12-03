import { useEffect, useState } from "react";
import { Avatar } from "@vector-im/compound-web";
import { mediaUrl, sdk } from "./matrix";
import { dmPartnerId, isDM, roomTitle } from "./rooms";

export default function RoomAvatar({ room, size = "44px" }: { room: sdk.Room; size?: string }) {
  const pid = isDM(room) ? dmPartnerId(room) : undefined;
  const mxc = (pid ? room.getMember(pid)?.getMxcAvatarUrl() : undefined) ?? room.getMxcAvatarUrl() ?? undefined;
  const [src, setSrc] = useState<string>();
  useEffect(() => { let live = true; mediaUrl(mxc, { w: 96, h: 96 })?.then((u) => live && setSrc(u)).catch(() => {}); return () => { live = false; }; }, [mxc]);
  return <Avatar id={pid ?? room.roomId} name={roomTitle(room)} src={src} size={size} />;
}
