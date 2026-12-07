"""Body-specific authored poses. Targets are composed before the normal motion sender."""
import math

from vivis.motion.mapping import read_json


def load_poses(robot):
    if 'expression_library' not in robot.definition:
        return {}
    data = read_json(robot.resolve('expression_library'))
    if data.get('schema') != 'yinao-expression-library-1.0':
        raise ValueError('Unknown expression library')
    poses = {}
    for item in data['expressions']:
        name = item['name']
        points = {}
        for pair in item['positions']:
            axis, value = pair['id'], pair['position']
            motor = robot.axes[axis]
            if (axis in points or not motor['playback_enabled'] or axis in robot.definition['excluded_actuator_ids']
                    or axis in (32, 33, 34) or type(value) is not int
                    or not motor['safe_min'] <= value <= motor['safe_max']):
                raise ValueError(f'Invalid authored endpoint {name}: {axis}={value}')
            points[axis] = value
        if not name or name in poses or len(points) != item['posSize']:
            raise ValueError('Invalid authored pose: '+name)
        poses[name] = points
    return poses


def scaled_mix(values, intensity):
    scale = intensity / max(1., sum(values.values()))
    return {name: value * scale for name, value in values.items()}


def validate_mix(values, poses):
    if (not isinstance(values, dict) or not values.keys() <= poses.keys()
            or any(type(v) not in (int, float) or not math.isfinite(v) or not 0 <= v <= 1
                   for v in values.values())):
        raise ValueError('Unknown authored pose or strength outside 0..1')


class PoseMixer:
    def __init__(self, poses, ids, neutral):
        self.poses = poses
        self.index = {axis: i for i, axis in enumerate(ids)}
        self.neutral = neutral
        self.strengths = {}
        self.axes = set().union(*(p.keys() for p in poses.values()))

    def axes_for(self, name):
        # An empty authored neutral releases facial displacement within the library scope.
        return self.poses[name].keys() or self.axes

    def apply(self, target, mix, dt, attack, release, blocked):
        if not mix and not self.strengths:
            return target
        total = max(1., sum(mix.values()))
        for name in self.strengths.keys() | mix.keys():
            old = self.strengths.get(name, 0.)
            goal = mix.get(name, 0.) / total
            rate = attack if goal > old else release
            value = old + (goal-old)*(-math.expm1(-dt/rate))
            if value > 1e-5:
                self.strengths[name] = value
            else:
                self.strengths.pop(name, None)
        # Different attack and release times can overlap; keep a convex blend.
        norm = max(1., sum(self.strengths.values()))
        base = target.copy()
        for name, strength in self.strengths.items():
            for axis in self.axes_for(name):
                if axis in blocked or axis not in self.index:
                    continue
                i = self.index[axis]
                endpoint = self.poses[name].get(axis, self.neutral[i])
                target[i] += strength/norm * (endpoint-base[i])
        return target
