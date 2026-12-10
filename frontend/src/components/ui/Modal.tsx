"use client";

import { ReactNode } from "react";
import { tx } from "@/lib/i18n/core";

interface ModalProps {
  open: boolean;
  onClose: () => void;
  title: string;
  children: ReactNode;
}

export function Modal({ open, onClose, title, children }: ModalProps) {
  if (!open) return null;
  return (
    // the page scrolls inside the overlay: a form taller than a phone screen stays reachable (m-auto keeps it centred
    // when it fits, without cutting off its top when it does not)
    <div className="fixed inset-0 z-50 flex overflow-y-auto p-2 sm:p-4">
      <div className="fixed inset-0 bg-black/60 backdrop-blur-sm" onClick={onClose} />
      <div className="glass-modal relative z-10 m-auto w-full max-w-lg p-6">
        <div className="mb-4 flex items-center justify-between">
          <h2 className="text-lg font-semibold text-gray-900">{title}</h2>
          <button
            onClick={onClose}
            className="glow-button-secondary !px-2 !py-1 text-lg leading-none"
            aria-label={tx("Close")}
          >
            &times;
          </button>
        </div>
        {children}
      </div>
    </div>
  );
}
