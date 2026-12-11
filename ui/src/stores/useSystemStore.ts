import { create } from 'zustand';
import type { PowerStatus } from '../types/power';
import type { IWRSetupStatus } from '../types/shot';
import type { ReadyLight } from '../types/readyLight';
import type { SimShotInfo, SimShotNotSent, SimStatus } from '../types/socket';

export type Handed = 'RH' | 'LH';
/** Who set the hand in force: a connected simulator wins over the kiosk's choice. */
export type HandedSource = 'simulator' | 'profile' | 'setup' | 'default';
export const HANDED_SOURCES: readonly HandedSource[] = ['simulator', 'profile', 'setup', 'default'];

interface SystemState {
  connected: boolean;
  mockMode: boolean;
  debugMode: boolean;
  cloudUploadState: 'idle' | 'running' | 'complete' | 'error';
  cloudUploadMessage: string;
  simStatuses: Record<string, SimStatus>;
  latestSimShots: Record<string, SimShotInfo>;
  /** The latest shot withheld from the simulators, if any. */
  simShotNotSent: SimShotNotSent | null;
  serverClub: string | null;
  handed: Handed | null;
  handedSource: HandedSource | null;
  powerStatus: PowerStatus | null;
  iwrSetup: IWRSetupStatus | null;
  readyLight: ReadyLight | null;
  setConnected: (connected: boolean) => void;
  setMockMode: (mockMode: boolean) => void;
  setDebugMode: (debugMode: boolean) => void;
  setCloudUploadStatus: (state: SystemState['cloudUploadState'], message: string) => void;
  setSimStatus: (status: SimStatus) => void;
  setLatestSimShot: (shot: SimShotInfo) => void;
  setSimShotNotSent: (notSent: SimShotNotSent | null) => void;
  setServerClub: (club: string | null) => void;
  setHanded: (handed: Handed | null, source?: HandedSource | null) => void;
  setPowerStatus: (status: PowerStatus) => void;
  setIwrSetup: (status: IWRSetupStatus | null) => void;
  setReadyLight: (light: ReadyLight | null) => void;
}

export const useSystemStore = create<SystemState>((set) => ({
  connected: false,
  mockMode: false,
  debugMode: false,
  cloudUploadState: 'idle',
  cloudUploadMessage: '',
  simStatuses: {},
  latestSimShots: {},
  simShotNotSent: null,
  serverClub: null,
  handed: null,
  handedSource: null,
  powerStatus: null,
  iwrSetup: null,
  readyLight: null,
  setConnected: (connected) => set({ connected }),
  setMockMode: (mockMode) => set({ mockMode }),
  setDebugMode: (debugMode) => set({ debugMode }),
  setCloudUploadStatus: (cloudUploadState, cloudUploadMessage) => set({ cloudUploadState, cloudUploadMessage }),
  setSimStatus: (status) =>
    set((state) => ({
      simStatuses: { ...state.simStatuses, [status.target]: status },
    })),
  setLatestSimShot: (shot) =>
    set((state) => ({
      latestSimShots: { ...state.latestSimShots, [shot.target]: shot },
    })),
  setSimShotNotSent: (simShotNotSent) => set({ simShotNotSent }),
  setServerClub: (serverClub) => set({ serverClub }),
  setHanded: (handed, source = null) => set({ handed, handedSource: source }),
  setPowerStatus: (status) => set({ powerStatus: status }),
  setIwrSetup: (iwrSetup) => set({ iwrSetup }),
  setReadyLight: (readyLight) => set({ readyLight }),
}));
