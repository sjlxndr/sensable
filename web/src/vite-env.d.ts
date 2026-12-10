// SPDX-License-Identifier: Apache-2.0
/// <reference types="vite/client" />

// Stamped by the image build (./sensable passes it as the SENSABLE_BUILD_REF build arg; the
// Dockerfile web stage exports it as VITE_BUILD_REF before `vite build`): the version tag or commit.
interface ImportMetaEnv {
  readonly VITE_BUILD_REF?: string;
}
