//
//  AnyScheduler+AppQueues.swift
//
//
//  Created by Daniel Byon on 10/27/22.
//

import CombineSchedulers
import Foundation

extension AnyScheduler
where Self.SchedulerOptions == DispatchQueue.SchedulerOptions, Self.SchedulerTimeType == DispatchQueue.SchedulerTimeType
{
  /// Queue for high-priority application work.
  public static var appHighPriority: Self { DispatchQueue.appHighPriority.eraseToAnyScheduler() }

  /// Queue for regular application processing.
  public static var appProcessing: Self { DispatchQueue.appProcessing.eraseToAnyScheduler() }

  /// Queue for background maintenance.
  public static var appMaintenance: Self { DispatchQueue.appMaintenance.eraseToAnyScheduler() }
}
