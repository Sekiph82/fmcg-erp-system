import { apiClient } from "./api";

export type TripStatus = "PLANNED" | "LOADING" | "IN_TRANSIT" | "COMPLETED" | "CANCELLED";
export type TripOrderStatus = "PENDING" | "DELIVERED" | "PARTIAL" | "FAILED" | "RESCHEDULED";

export interface TripOrder {
  id: string;
  shipment_id: string;
  shipment_no?: string;
  customer_name?: string;
  delivery_sequence: number;
  status: TripOrderStatus;
  failure_reason?: string;
  notes?: string;
}

export interface DeliveryTrip {
  id: string;
  trip_no: string;
  trip_date: string;
  vehicle_plate?: string;
  vehicle_type?: string;
  driver_name?: string;
  driver_phone?: string;
  driver_user_id?: string | null;  // the driver's login: the trip then shows in their Field App
  warehouse_id?: string;
  rep_id?: string;
  rep_name?: string;
  status: TripStatus;
  capacity_kg?: number;
  route_notes?: string;
  departed_at?: string;
  returned_at?: string;
  created_at: string;
  order_count: number;
  orders: TripOrder[];
}

export interface ProofOfDelivery {
  id: string;
  shipment_id: string;
  trip_order_id?: string;
  received_by?: string;
  signature_text?: string;
  photo_url?: string;
  delivered_at?: string;
  gps_lat?: number;
  gps_lng?: number;
  notes?: string;
  confirmed_by_id?: string;
  created_at: string;
}

export interface ShipmentCrate { id: string; seq: number; code: string; status: "PACKED" | "LOADED" | "DELIVERED"; trip_id: string | null; loaded_at: string | null }
export interface TripLoadStatus {
  trip_id: string; trip_no: string; trip_status: TripStatus; expected: number; loaded: number; missing: string[]; empties_collected: number;
  crates: { code: string; seq: number; stop: number; shipment_no: string; status: string; loaded: boolean }[];
}

export const deliveryApi = {
  // M56.S02.T003 order crates and scan-to-load
  crates: (shipmentId: string) =>
    apiClient.get<ShipmentCrate[]>(`/api/v1/delivery/shipments/${shipmentId}/crates`).then((r) => r.data),
  packCrates: (shipmentId: string, count: number) =>
    apiClient.post<ShipmentCrate[]>(`/api/v1/delivery/shipments/${shipmentId}/crates`, { count }).then((r) => r.data),
  tripLoad: (tripId: string) =>
    apiClient.get<TripLoadStatus>(`/api/v1/delivery/trips/${tripId}/load`).then((r) => r.data),
  loadScan: (tripId: string, code: string) =>
    apiClient.post<{ code: string; stop: number; seq: number; duplicate: boolean }>(`/api/v1/delivery/trips/${tripId}/load-scan`, { code }).then((r) => r.data),
  driverLogins: () =>
    apiClient.get<{ id: string; name: string }[]>("/api/v1/delivery/driver-logins").then((r) => r.data),
  listTrips: (params?: { status?: TripStatus }) =>
    apiClient.get<DeliveryTrip[]>("/api/v1/delivery/trips", { params }).then((r) => r.data),
  createTrip: (data: Partial<DeliveryTrip> & { orders?: Partial<TripOrder>[] }) =>
    apiClient.post<DeliveryTrip>("/api/v1/delivery/trips", data).then((r) => r.data),
  getTrip: (id: string) =>
    apiClient.get<DeliveryTrip>(`/api/v1/delivery/trips/${id}`).then((r) => r.data),
  updateTrip: (id: string, data: Partial<DeliveryTrip>) =>
    apiClient.patch<DeliveryTrip>(`/api/v1/delivery/trips/${id}`, data).then((r) => r.data),

  listPods: () =>
    apiClient.get<ProofOfDelivery[]>("/api/v1/delivery/pod").then((r) => r.data),
  getPodByShipment: (shipmentId: string) =>
    apiClient.get<ProofOfDelivery>(`/api/v1/delivery/pod/shipment/${shipmentId}`).then((r) => r.data),
};
