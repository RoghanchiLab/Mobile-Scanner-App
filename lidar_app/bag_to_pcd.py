#!/usr/bin/env python3
"""Export PointCloud2 frames from a rosbag2 recording to .pcd files.

Usage (with ROS 2 sourced):
    python3 bag_to_pcd.py ~/lidar_scans/bag_20261103_120000
    python3 bag_to_pcd.py BAG --every 10            # every 10th frame
    python3 bag_to_pcd.py BAG --merge               # all frames in one file

--merge just stacks frames in the sensor frame, so it is only useful while the
scanner was standing still. For a moving scanner, run the bag through a SLAM /
odometry tool (see README) to get one registered map.
"""

import argparse
from pathlib import Path

import numpy as np
import yaml
from rclpy.serialization import deserialize_message
from rosbag2_py import ConverterOptions, SequentialReader, StorageOptions
from sensor_msgs.msg import PointCloud2

from lidar_app import cloud_msg_to_array, write_pcd


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("bag", type=Path, help="bag folder (contains metadata.yaml)")
    p.add_argument("--topic", help="PointCloud2 topic (default: first one in the bag)")
    p.add_argument("--out", type=Path, help="output folder (default: <bag>_pcd)")
    p.add_argument("--every", type=int, default=1, help="keep every Nth frame (default: 1)")
    p.add_argument("--merge", action="store_true", help="write all kept frames into one merged.pcd")
    args = p.parse_args()

    bag = args.bag.expanduser().resolve()
    meta = yaml.safe_load((bag / "metadata.yaml").read_text())["rosbag2_bagfile_information"]
    storage_id = meta.get("storage_identifier", "sqlite3")

    reader = SequentialReader()
    reader.open(StorageOptions(uri=str(bag), storage_id=storage_id),
                ConverterOptions(input_serialization_format="cdr", output_serialization_format="cdr"))
    cloud_topics = [t.name for t in reader.get_all_topics_and_types() if t.type == "sensor_msgs/msg/PointCloud2"]
    if not cloud_topics:
        raise SystemExit("No sensor_msgs/PointCloud2 topics in this bag")
    topic = args.topic or cloud_topics[0]
    if topic not in cloud_topics:
        raise SystemExit(f"{topic} not found. PointCloud2 topics in bag: {', '.join(cloud_topics)}")

    out = (args.out or bag.parent / f"{bag.name}_pcd").expanduser().resolve()
    out.mkdir(parents=True, exist_ok=True)

    index, written, merged = 0, 0, []
    while reader.has_next():
        name, data, stamp_ns = reader.read_next()
        if name != topic:
            continue
        index += 1
        if (index - 1) % args.every:
            continue
        pts = cloud_msg_to_array(deserialize_message(data, PointCloud2))
        if args.merge:
            merged.append(pts)
        else:
            write_pcd(out / f"frame_{index:06d}_{stamp_ns}.pcd", pts)
        written += 1

    if args.merge:
        all_pts = np.concatenate(merged) if merged else np.zeros((0, 4), np.float32)
        write_pcd(out / "merged.pcd", all_pts)
        print(f"Merged {written} frames ({len(all_pts):,} points) into {out / 'merged.pcd'}")
    else:
        print(f"Wrote {written} of {index} frames from {topic} to {out}")


if __name__ == "__main__":
    main()
