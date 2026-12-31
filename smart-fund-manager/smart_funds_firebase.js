/**
 * Smart Funds Manager - Firebase Auth & Cloud Firestore Sync Adapter
 * Uses isolated sf_* collections in project smart-speech-agent-shasta:
 *   - sf_meta/config
 *   - sf_organizations/{id}
 *   - sf_users/{id}          (NO passwords stored in Firestore)
 *   - sf_chapters/{slug}
 *   - sf_projects/{slug}
 *   - sf_volunteers/{slug}
 *   - sf_transactions/{id}
 */
(function (window) {
  'use strict';

  const FIREBASE_CONFIG = {
    apiKey: "AIzaSyA_51XkuKZIs3zYbc43RrUrl4kVru9I5TI",
    authDomain: "smart-speech-agent-shasta.firebaseapp.com",
    projectId: "smart-speech-agent-shasta",
    storageBucket: "smart-speech-agent-shasta.firebasestorage.app",
    messagingSenderId: "413143054498",
    appId: "1:413143054498:web:12eb6b6d76b250e4ea7ffb",
    measurementId: "G-6M3D9WV2HM"
  };

  const SDK_VERSION = "11.0.2";
  const SF_APP_NAME = "smart-funds-manager";
  let servicesPromise = null;

  function slugify(text) {
    const s = String(text || '').toLowerCase().replace(/[^a-z0-9]+/g, '-').replace(/(^-|-$)/g, '');
    return s.slice(0, 96) || 'item';
  }

  async function getServices() {
    if (!servicesPromise) {
      servicesPromise = (async () => {
        const [appMod, authMod, fsMod] = await Promise.all([
          import(`https://www.gstatic.com/firebasejs/${SDK_VERSION}/firebase-app.js`),
          import(`https://www.gstatic.com/firebasejs/${SDK_VERSION}/firebase-auth.js`),
          import(`https://www.gstatic.com/firebasejs/${SDK_VERSION}/firebase-firestore.js`)
        ]);
        // Use a dedicated named Firebase app + in-memory auth persistence so
        // signing out of Smart Funds Manager NEVER signs out of Explore More.
        const existingApp = appMod.getApps().find(a => a.name === SF_APP_NAME);
        const app = existingApp || appMod.initializeApp(FIREBASE_CONFIG, SF_APP_NAME);
        const auth = authMod.getAuth(app);
        try {
          await authMod.setPersistence(auth, authMod.inMemoryPersistence);
        } catch (e) {}
        const db = fsMod.getFirestore(app);
        return { app, auth, db, authMod, fsMod };
      })().catch(err => {
        servicesPromise = null;
        throw err;
      });
    }
    return servicesPromise;
  }

  function stripPassword(user) {
    if (!user) return user;
    const copy = Object.assign({}, user);
    delete copy.password;
    delete copy.password_hash;
    return copy;
  }

  const SmartFundsDB = {
    enabled: true,
    synced: false,

    async getAuthState() {
      const { auth } = await getServices();
      return auth.currentUser;
    },

    async signInWithFirebase(email, password) {
      const { auth, authMod } = await getServices();
      const cred = await authMod.signInWithEmailAndPassword(auth, email.trim().toLowerCase(), password);
      return cred.user;
    },

    async createAuthUser(email, password, displayName) {
      const { auth, authMod } = await getServices();
      const cred = await authMod.createUserWithEmailAndPassword(auth, email.trim().toLowerCase(), password);
      if (displayName) {
        try {
          await authMod.updateProfile(cred.user, { displayName });
        } catch (e) {}
      }
      return cred.user;
    },

    async signOutFirebase() {
      try {
        const { auth, authMod } = await getServices();
        await authMod.signOut(auth);
      } catch (e) {}
    },

    async updateCurrentUserPassword(newPassword) {
      const { auth, authMod } = await getServices();
      if (!auth.currentUser) {
        throw new Error('No active Firebase session.');
      }
      await authMod.updatePassword(auth.currentUser, newPassword);
      return true;
    },

    async sendResetEmail(email) {
      const { auth, authMod } = await getServices();
      await authMod.sendPasswordResetEmail(auth, email.trim().toLowerCase());
      return true;
    },

    async ensureAuthenticatedForRead() {
      const { auth } = await getServices();
      return !!auth.currentUser;
    },

    async loadAllFromFirestore() {
      const { auth, db, fsMod } = await getServices();
      if (!auth.currentUser) return null;

      const [orgSnap, userSnap, chapSnap, projSnap, volSnap, txSnap] = await Promise.all([
        fsMod.getDocs(fsMod.collection(db, 'sf_organizations')),
        fsMod.getDocs(fsMod.collection(db, 'sf_users')),
        fsMod.getDocs(fsMod.collection(db, 'sf_chapters')),
        fsMod.getDocs(fsMod.collection(db, 'sf_projects')),
        fsMod.getDocs(fsMod.collection(db, 'sf_volunteers')),
        fsMod.getDocs(fsMod.collection(db, 'sf_transactions'))
      ]);

      if (chapSnap.empty && userSnap.empty) {
        return null;
      }

      const toList = (snap) => snap.docs.map(d => Object.assign({}, d.data()));
      const result = {
        organization: "Chirag Hope",
        organizations: toList(orgSnap),
        users: toList(userSnap).map(stripPassword),
        chapters: toList(chapSnap),
        projects: toList(projSnap),
        volunteers: toList(volSnap),
        transactions: toList(txSnap).sort((a, b) => String(b.date || '').localeCompare(String(a.date || '')))
      };
      this.synced = true;
      return result;
    },

    async saveCollectionDoc(collectionName, docId, payload) {
      const { auth, db, fsMod } = await getServices();
      if (!auth.currentUser) {
        throw new Error('Not signed in to Firebase. Please sign out and sign back in.');
      }
      const allowedUserKeys = [
        'id', 'authUid', 'name', 'email', 'username', 'role',
        'chapter', 'organization', 'status', 'createdAt', 'updatedAt'
      ];
      let clean = Object.assign({}, payload, {
        updatedAt: new Date().toISOString()
      });
      if (collectionName === 'sf_users') {
        const sanitized = {};
        allowedUserKeys.forEach(k => {
          if (clean[k] !== undefined && clean[k] !== null) {
            sanitized[k] = clean[k];
          }
        });
        sanitized.id = String(sanitized.id || docId);
        sanitized.updatedAt = new Date().toISOString();
        clean = sanitized;
      }
      await fsMod.setDoc(fsMod.doc(db, collectionName, docId), clean, { merge: true });
      return true;
    },

    async syncFullStateToFirestore(state) {
      try {
        const { auth, db, fsMod } = await getServices();
        if (!auth.currentUser || !state) return false;
        const now = new Date().toISOString();
        const batchWrites = [];

        const allowedUserKeys = [
          'id', 'authUid', 'name', 'email', 'username', 'role',
          'chapter', 'organization', 'status', 'createdAt', 'updatedAt'
        ];
        const queue = (col, id, data) => {
          let clean = Object.assign({}, data, { id, updatedAt: now });
          if (col === 'sf_users') {
            const sanitized = {};
            allowedUserKeys.forEach(k => {
              if (clean[k] !== undefined && clean[k] !== null) {
                sanitized[k] = clean[k];
              }
            });
            sanitized.id = String(id);
            sanitized.updatedAt = now;
            clean = sanitized;
          }
          batchWrites.push(fsMod.setDoc(fsMod.doc(db, col, id), clean, { merge: true }));
        };

        (state.organizations || []).forEach(o => queue('sf_organizations', o.id || `org-${slugify(o.name)}`, o));
        (state.users || []).forEach(u => queue('sf_users', u.id || `u-${slugify(u.email)}`, u));
        (state.chapters || []).forEach(c => queue('sf_chapters', c.id || slugify(c.name), c));
        (state.projects || []).forEach(p => queue('sf_projects', p.id || slugify(p.name), p));
        (state.volunteers || []).forEach(v => queue('sf_volunteers', v.id || slugify(v.name), v));
        (state.transactions || []).forEach(t => queue('sf_transactions', t.id || `tx-${slugify(t.project || 'tx')}`, t));

        await Promise.all(batchWrites);
        this.synced = true;
        return true;
      } catch (err) {
        console.warn('Firestore full sync notice:', err);
        return false;
      }
    },

    async bindAuthListener(callback) {
      const { auth, authMod } = await getServices();
      return authMod.onAuthStateChanged(auth, callback);
    },

    slugify
  };

  window.SmartFundsDB = SmartFundsDB;
})(window);
