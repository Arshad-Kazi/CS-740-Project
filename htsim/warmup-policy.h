/*
 * Warm-up source-selection policies.
 *
 * Warming a GPU node means getting `stateBytes` of model weights onto it
 * before it can serve. Where those bytes come from is a scheduling decision,
 * and it is the decision this project exists to study. Policies are therefore
 * pluggable: the simulator executes whatever transfers a policy asks for and
 * never needs to know which strategy is running.
 *
 * A policy returns PullTasks -- (source, byte range) pairs. The manager opens
 * one TCP flow per task, and the node becomes ready when every byte of the
 * state has arrived. onTaskComplete lets adaptive policies re-plan as
 * transfers finish, which is what chunked and tree-structured strategies need.
 *
 * Three source tiers, with genuinely different costs:
 *
 *   central storage   slow (read-rate limited), but costs the serving
 *                     fleet nothing
 *   same-rack peer    fast (NVLink-class interconnect) and nearly free,
 *                     but only if some node in that rack already has
 *                     the weights
 *   cross-rack peer   fast-ish, but crosses the normal fabric and consumes
 *                     the donor's egress NIC, competing with its serving
 *                     traffic
 *
 * Which is why "pull from a peer" is not obviously the right answer.
 */
#ifndef WARMUP_POLICY_H
#define WARMUP_POLICY_H

#include "weight-transfer-pool.h"

#include <algorithm>
#include <cstdint>
#include <deque>
#include <functional>
#include <map>
#include <random>
#include <string>
#include <vector>

/* One transfer: `length` bytes starting at `offset`, from `source`. */
struct PullTask
{
    static const int STORAGE = -1;   // central storage rather than a peer

    int source;          // STORAGE, or a node id
    uint64_t offset;     // byte offset into the model state
    uint64_t length;     // bytes to move
    int core;            // fabric core index (>= 0), or -1 for ECMP
    int dstNode;         // target node (>= 0) for relay follow-ups, or -1 for current node

    PullTask() : source(STORAGE), offset(0), length(0), core(-1), dstNode(-1) {}
    PullTask(int src, uint64_t off, uint64_t len, int c = -1, int dst = -1)
        : source(src), offset(off), length(len), core(c), dstNode(dst) {}

    bool fromStorage() const { return source == STORAGE; }
};

/*
 * Read-only view of the fleet, handed to a policy when it plans. Implemented
 * by GpuFleet. Policies see only what a real scheduler could see.
 */
class FleetView
{
    public:
        virtual ~FleetView() {}

        virtual uint32_t nNodes() const = 0;
        virtual uint32_t nRacks() const = 0;
        virtual uint32_t nStorageNodes() const = 0;
        virtual uint64_t stateBytes() const = 0;

        /* Does this node hold a complete copy of the weights? */
        virtual bool hasWeights(uint32_t node) const = 0;

        /* Which rack a node sits in. Same-rack peers share the fast path. */
        virtual uint32_t rackOf(uint32_t node) const = 0;

        /* Serving load of a node, 0 .. ~1. Pulling from a busy node taxes
         * its egress link, so a load-aware policy should consult this. */
        virtual double loadOf(uint32_t node) = 0;

        /* How many warm-up transfers this node is currently sourcing.
         * Lets a policy spread donation rather than hammering one peer. */
        virtual uint32_t donationsInFlight(uint32_t node) const = 0;

        /* Every node that currently holds the weights. */
        virtual const std::vector<uint32_t>& residentNodes() const = 0;
};

class WarmupPolicy
{
    public:
        virtual ~WarmupPolicy() {}

        virtual const char *name() const = 0;

        /* Transfers to start in order to warm `node`. Returning an empty
         * vector means "cannot warm this node right now"; the manager will
         * ask again at the next control tick. */
        virtual std::vector<PullTask> plan(uint32_t node, FleetView &view) = 0;

        /* One of this node's transfers finished. Return any follow-up
         * transfers. The default (no follow-up) suits single-shot policies. */
        virtual std::vector<PullTask> onTaskComplete(uint32_t node,
                                                     const PullTask &done,
                                                     FleetView &view)
        {
            (void)node; (void)done; (void)view;
            return std::vector<PullTask>();
        }
};

/*
 * Baseline: every node pulls the whole state from central storage.
 * Storage bandwidth is shared, so k concurrent warm-ups each take k times
 * as long -- scale-up latency grows with scale-up size.
 */
class StorageOnlyPolicy : public WarmupPolicy
{
    public:
        const char *name() const { return "storage"; }

        std::vector<PullTask> plan(uint32_t node, FleetView &view)
        {
            (void)node;
            std::vector<PullTask> tasks;
            tasks.push_back(PullTask(PullTask::STORAGE, 0, view.stateBytes()));
            return tasks;
        }
};

/*
 * Peer-assisted: prefer a donor in the same rack (fast interconnect, and it
 * does not touch the fabric at all), then the least-loaded donor elsewhere,
 * and fall back to storage only when nobody holds the weights yet.
 *
 * The fallback matters more than it looks: at the start of a surge *no* node
 * has the weights, so the first pull in each rack must come from storage.
 * Peer distribution is an epidemic, and seeding is its rate limit.
 */
class NearestPeerPolicy : public WarmupPolicy
{
    public:
        NearestPeerPolicy(bool allowCrossRack = true)
            : _allowCrossRack(allowCrossRack) {}

        const char *name() const
        {
            return _allowCrossRack ? "peer" : "peer-racklocal";
        }

        std::vector<PullTask> plan(uint32_t node, FleetView &view)
        {
            std::vector<PullTask> tasks;
            int donor = pickDonor(node, view);
            tasks.push_back(PullTask(donor, 0, view.stateBytes()));
            return tasks;
        }

    protected:
        /* Returns a node id, or PullTask::STORAGE if no peer is suitable. */
        int pickDonor(uint32_t node, FleetView &view)
        {
            const std::vector<uint32_t> &resident = view.residentNodes();
            uint32_t myRack = view.rackOf(node);

            int bestLocal = PullTask::STORAGE, bestRemote = PullTask::STORAGE;
            double bestLocalCost = 1e9, bestRemoteCost = 1e9;

            for (size_t i = 0; i < resident.size(); i++) {
                uint32_t d = resident[i];
                if (d == node) {
                    continue;
                }
                /* Prefer idle donors: serving load plus transfers already
                 * being sourced, since both consume the donor's egress. */
                double cost = view.loadOf(d) + view.donationsInFlight(d);

                if (view.rackOf(d) == myRack) {
                    if (cost < bestLocalCost) {
                        bestLocalCost = cost;
                        bestLocal = (int)d;
                    }
                } else if (cost < bestRemoteCost) {
                    bestRemoteCost = cost;
                    bestRemote = (int)d;
                }
            }

            if (bestLocal != PullTask::STORAGE) {
                return bestLocal;   // same rack: fast path, no fabric cost
            }
            if (_allowCrossRack && bestRemote != PullTask::STORAGE) {
                return bestRemote;
            }
            return PullTask::STORAGE;   // nobody has it yet: seed from storage
        }

    private:
        bool _allowCrossRack;
};

/*
 * Peer-assisted with configurable cross-rack transfer scheme:
 *   1. Prefer a same-rack active peer over fast NVLink (100G, no fabric cost).
 *   2. If no active peer exists anywhere, seed from central storage.
 *   3. Otherwise (no same-rack peer available), use k_peers, single, or relay
 *      across racks with CSIG WRR or ECMP core selection.
 */
class CsigPeerPolicy : public NearestPeerPolicy
{
    public:
        CsigPeerPolicy(WeightTransferPool::TransferMode mode,
                       uint32_t nCore,
                       uint32_t transferK,
                       uint32_t transferFanout,
                       uint64_t chunkSize,
                       bool transferEcmp,
                       uint32_t rngSeed,
                       csig_metric_fn_t csigMetricFn,
                       bool crossRackOnly = false)
            : NearestPeerPolicy(true),
              _mode(mode),
              _nCore(nCore > 0 ? nCore : 1),
              _k(transferK > 0 ? transferK : 1),
              _fanout(transferFanout > 0 ? transferFanout : 2),
              _chunkSize(chunkSize > 0 ? chunkSize : 100000),
              _ecmp(transferEcmp),
              _rng(rngSeed),
              _csigMetricFn(csigMetricFn),
              _crossRackOnly(crossRackOnly) {}

        const char *name() const
        {
            switch (_mode) {
                case WeightTransferPool::SINGLE_DONOR: return "peer-single";
                case WeightTransferPool::RELAY:        return "peer-relay";
                case WeightTransferPool::K_PEERS:
                default:                               return "peer-k_peers";
            }
        }

        std::vector<PullTask> plan(uint32_t node, FleetView &view)
        {
            const std::vector<uint32_t> &resident = view.residentNodes();
            if (resident.empty()) {
                std::vector<PullTask> tasks;
                tasks.push_back(PullTask(PullTask::STORAGE, 0, view.stateBytes()));
                return tasks;
            }

            /* 1. Same-rack NVLink first (fast, free), unless crossRackOnly is set. */
            uint32_t myRack = view.rackOf(node);
            if (!_crossRackOnly) {
                int bestLocal = PullTask::STORAGE;
                double bestLocalCost = 1e9;
                for (size_t i = 0; i < resident.size(); i++) {
                    uint32_t d = resident[i];
                    if (d == node || view.rackOf(d) != myRack) continue;
                    double cost = view.loadOf(d) + view.donationsInFlight(d);
                    if (cost < bestLocalCost) {
                        bestLocalCost = cost;
                        bestLocal = (int)d;
                    }
                }
                if (bestLocal != PullTask::STORAGE) {
                    std::vector<PullTask> tasks;
                    tasks.push_back(PullTask(bestLocal, 0, view.stateBytes()));
                    return tasks;
                }
            }

            /* 2. No same-rack peer available: cross-rack transfer scheme. */
            if (_mode == WeightTransferPool::RELAY) {
                return planRelay(node, view);
            }
            if (_mode == WeightTransferPool::SINGLE_DONOR) {
                return planSingle(node, view);
            }
            return planKPeers(node, view);
        }

        std::vector<PullTask> onTaskComplete(uint32_t node,
                                             const PullTask &done,
                                             FleetView &view)
        {
            std::vector<PullTask> out;
            if (_mode != WeightTransferPool::RELAY) {
                return out;
            }
            _receivedChunks[node].push_back(done);
            std::map<uint32_t, std::vector<uint32_t> >::iterator it = _relayChildren.find(node);
            if (it == _relayChildren.end()) {
                return out;
            }
            uint32_t srcRack = view.rackOf(node);
            for (size_t i = 0; i < it->second.size(); i++) {
                uint32_t child = it->second[i];
                int core = (view.rackOf(child) != srcRack) ? pickCore(srcRack, node, child) : -1;
                out.push_back(PullTask((int)node, done.offset, done.length, core, (int)child));
            }
            return out;
        }

    private:
        std::vector<uint64_t> buildChunkSizes(uint64_t totalBytes) const
        {
            uint32_t n = (uint32_t)((totalBytes + _chunkSize - 1) / _chunkSize);
            if (n == 0) n = 1;
            std::vector<uint64_t> sizes(n);
            uint64_t rem = totalBytes;
            for (uint32_t i = 0; i < n; i++) {
                sizes[i] = (rem < _chunkSize) ? rem : _chunkSize;
                rem -= sizes[i];
            }
            return sizes;
        }

        std::vector<int> buildCoreSchedule(uint32_t x, uint32_t srcRack, uint32_t dstRack)
        {
            std::vector<int> cores(x, -1);
            if (srcRack == dstRack || _nCore <= 1 || _ecmp || !_csigMetricFn) {
                return cores; // -1 tells warmupRoute to use ECMP (or NVLink if same rack)
            }
            std::vector<double> w(_nCore, 1.0);
            for (uint32_t c = 0; c < _nCore; c++) {
                uint64_t abw = _csigMetricFn(srcRack, c);
                w[c] = (abw > 0) ? (double)abw : 1.0;
            }
            std::vector<uint32_t> sched = weightedRoundRobinSchedule(x, w);
            for (uint32_t i = 0; i < x; i++) {
                cores[i] = (int)sched[i];
            }
            return cores;
        }

        int pickCore(uint32_t srcRack, uint32_t srcNode, uint32_t dstNode)
        {
            if (_nCore <= 1 || _ecmp || !_csigMetricFn) {
                return -1;
            }
            std::vector<double> weights(_nCore, 1.0);
            double sumWeight = 0.0;
            for (uint32_t c = 0; c < _nCore; c++) {
                uint64_t abw = _csigMetricFn(srcRack, c);
                weights[c] = (abw > 0) ? (double)abw : 1.0;
                sumWeight += weights[c];
            }
            std::pair<uint32_t, uint32_t> key(srcNode, dstNode);
            std::vector<double> &cur = _onlineCoreWrr[key];
            if (cur.size() != _nCore) {
                cur = weights;
            } else {
                for (uint32_t c = 0; c < _nCore; c++) cur[c] += weights[c];
            }
            uint32_t best = 0;
            for (uint32_t c = 1; c < _nCore; c++) {
                if (cur[c] > cur[best]) best = c;
            }
            cur[best] -= sumWeight;
            return (int)best;
        }

        int pickBestCrossRackDonor(uint32_t node, FleetView &view)
        {
            const std::vector<uint32_t> &resident = view.residentNodes();
            uint32_t myRack = view.rackOf(node);
            int best = PullTask::STORAGE;
            double bestCap = -1.0;
            for (size_t i = 0; i < resident.size(); i++) {
                uint32_t d = resident[i];
                if (d == node) continue;
                if (_crossRackOnly && view.rackOf(d) == myRack) continue;
                double cap = 1.0 - view.loadOf(d);
                if (cap < 0.001) cap = 0.001;
                if (cap > bestCap) {
                    bestCap = cap;
                    best = (int)d;
                }
            }
            return best;
        }

        std::vector<PullTask> planSingle(uint32_t node, FleetView &view)
        {
            int donor = pickBestCrossRackDonor(node, view);
            if (donor == PullTask::STORAGE) {
                return std::vector<PullTask>(1, PullTask(PullTask::STORAGE, 0, view.stateBytes()));
            }
            std::vector<uint64_t> sizes = buildChunkSizes(view.stateBytes());
            uint32_t x = (uint32_t)sizes.size();
            std::vector<int> cores = buildCoreSchedule(x, view.rackOf((uint32_t)donor), view.rackOf(node));
            std::vector<PullTask> tasks;
            uint64_t off = 0;
            for (uint32_t i = 0; i < x; i++) {
                tasks.push_back(PullTask(donor, off, sizes[i], cores[i]));
                off += sizes[i];
            }
            return tasks;
        }

        std::vector<PullTask> planKPeers(uint32_t node, FleetView &view)
        {
            const std::vector<uint32_t> &resident = view.residentNodes();
            uint32_t myRack = view.rackOf(node);
            struct Cand { uint32_t id; double cap; };
            std::vector<Cand> cands;
            for (size_t i = 0; i < resident.size(); i++) {
                uint32_t d = resident[i];
                if (d == node) continue;
                if (_crossRackOnly && view.rackOf(d) == myRack) continue;
                double cap = 1.0 - view.loadOf(d);
                if (cap < 0.001) cap = 0.001;
                cands.push_back({d, cap});
            }
            if (cands.empty()) {
                return std::vector<PullTask>(1, PullTask(PullTask::STORAGE, 0, view.stateBytes()));
            }
            std::sort(cands.begin(), cands.end(), [](const Cand &a, const Cand &b) {
                return a.cap > b.cap;
            });
            uint32_t m = (_k < (uint32_t)cands.size()) ? _k : (uint32_t)cands.size();
            cands.resize(m);

            std::vector<uint64_t> sizes = buildChunkSizes(view.stateBytes());
            uint32_t totalChunks = (uint32_t)sizes.size();
            std::vector<double> w(m);
            for (uint32_t i = 0; i < m; i++) w[i] = cands[i].cap;
            std::vector<uint32_t> sched = weightedRoundRobinSchedule(totalChunks, w);

            std::vector<std::vector<std::pair<uint64_t, uint64_t> > > donorChunks(m);
            uint64_t off = 0;
            for (uint32_t c = 0; c < totalChunks; c++) {
                donorChunks[sched[c]].push_back(std::make_pair(off, sizes[c]));
                off += sizes[c];
            }

            std::vector<PullTask> tasks;
            uint32_t dstRack = view.rackOf(node);
            for (uint32_t i = 0; i < m; i++) {
                uint32_t x = (uint32_t)donorChunks[i].size();
                if (x == 0) continue;
                uint32_t src = cands[i].id;
                std::vector<int> cores = buildCoreSchedule(x, view.rackOf(src), dstRack);
                for (uint32_t j = 0; j < x; j++) {
                    tasks.push_back(PullTask((int)src, donorChunks[i][j].first,
                                             donorChunks[i][j].second, cores[j]));
                }
            }
            return tasks;
        }

        std::vector<PullTask> planRelay(uint32_t node, FleetView &view)
        {
            if (_relayAttached[node]) {
                return std::vector<PullTask>();
            }
            /* Prune relay parents that already finished warming (ACTIVE) or exhausted fanout. */
            while (!_relayQueue.empty()) {
                uint32_t p = _relayQueue.front();
                if (_relaySlots[p] == 0 || view.hasWeights(p)) {
                    _relayQueue.pop_front();
                } else {
                    break;
                }
            }
            if (!_relayQueue.empty()) {
                uint32_t parent = _relayQueue.front();
                _relaySlots[parent]--;
                if (_relaySlots[parent] == 0) {
                    _relayQueue.pop_front();
                }
                _relayChildren[parent].push_back(node);
                _relayAttached[node] = true;
                _relaySlots[node] = _fanout;
                _relayQueue.push_back(node);

                /* Forward any chunks parent has already received. */
                std::vector<PullTask> tasks;
                const std::vector<PullTask> &recvd = _receivedChunks[parent];
                uint32_t srcRack = view.rackOf(parent);
                uint32_t dstRack = view.rackOf(node);
                for (size_t i = 0; i < recvd.size(); i++) {
                    int core = (dstRack != srcRack) ? pickCore(srcRack, parent, node) : -1;
                    tasks.push_back(PullTask((int)parent, recvd[i].offset, recvd[i].length, core));
                }
                return tasks;
            }

            /* Root of a new relay wave: 1 best active donor sends all chunks to `node`. */
            int donor = pickBestCrossRackDonor(node, view);
            if (donor == PullTask::STORAGE) {
                return std::vector<PullTask>(1, PullTask(PullTask::STORAGE, 0, view.stateBytes()));
            }
            _relayAttached[node] = true;
            _relaySlots[node] = _fanout;
            _relayQueue.push_back(node);

            std::vector<uint64_t> sizes = buildChunkSizes(view.stateBytes());
            uint32_t x = (uint32_t)sizes.size();
            std::vector<int> cores = buildCoreSchedule(x, view.rackOf((uint32_t)donor), view.rackOf(node));
            std::vector<PullTask> tasks;
            uint64_t off = 0;
            for (uint32_t i = 0; i < x; i++) {
                tasks.push_back(PullTask(donor, off, sizes[i], cores[i]));
                off += sizes[i];
            }
            return tasks;
        }

        WeightTransferPool::TransferMode _mode;
        uint32_t _nCore;
        uint32_t _k;
        uint32_t _fanout;
        uint64_t _chunkSize;
        bool _ecmp;
        std::mt19937 _rng;
        csig_metric_fn_t _csigMetricFn;
        bool _crossRackOnly;

        std::deque<uint32_t> _relayQueue;
        std::map<uint32_t, uint32_t> _relaySlots;
        std::map<uint32_t, bool> _relayAttached;
        std::map<uint32_t, std::vector<uint32_t> > _relayChildren;
        std::map<uint32_t, std::vector<PullTask> > _receivedChunks;
        std::map<std::pair<uint32_t, uint32_t>, std::vector<double> > _onlineCoreWrr;
};

inline WarmupPolicy *makeWarmupPolicy(const std::string &name)
{
    if (name == "storage")        return new StorageOnlyPolicy();
    if (name == "peer")           return new NearestPeerPolicy(true);
    if (name == "peer-racklocal") return new NearestPeerPolicy(false);
    return NULL;
}

#endif /* WARMUP_POLICY_H */
